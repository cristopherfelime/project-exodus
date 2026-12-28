"""Read exported Parquet marts into :class:`MartSnapshot` without opening DuckDB."""

from __future__ import annotations

import hashlib
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Protocol

import pyarrow.parquet as pq

from exodus.config.workspace import ClientWorkspace
from exodus.marts.snapshot import (
    DqCheckSnapshot,
    DqExclusionsSnapshot,
    DqScorecardSnapshot,
    MartProvenance,
    MartSnapshot,
)
from exodus.warehouse.run_results import DbtRunSummary, parse_run_results

MART_NAMES: tuple[str, ...] = (
    "mart_monthly_kpis",
    "mart_channel_matrix",
    "mart_meta_campaigns",
    "mart_google_campaigns",
    "mart_product_refund_health",
    "mart_dq_scorecard",
)

EXCLUSION_CHECK_IDS: frozenset[str] = frozenset(
    {
        "voided_orders",
        "pending_orders",
        "null_customer_key_orders",
        "direct_or_organic_share",
        "meta_sentinel_cells",
    }
)


class MartReader(Protocol):
    """Protocol for loading a client's read-only :class:`MartSnapshot`."""

    def load(
        self,
        workspace: ClientWorkspace,
        month: str,
        *,
        run_summary: DbtRunSummary | None = None,
    ) -> MartSnapshot: ...


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_value(value: Any) -> Any:
    if isinstance(value, Decimal):
        return float(value)
    return value


def _read_parquet_rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"Expected exported mart Parquet file not found: {path}")
    table = pq.read_table(path)
    return [{k: _normalize_value(v) for k, v in row.items()} for row in table.to_pylist()]


def _prior_month(month: str) -> str:
    year_str, mon_str = month.split("-")
    year, mon = int(year_str), int(mon_str)
    if mon == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{mon - 1:02d}"


def _merge_dq_scorecard(
    sql_rows: list[dict[str, Any]],
    report_month: str,
    run_summary: DbtRunSummary,
) -> DqScorecardSnapshot:
    month_rows = [r for r in sql_rows if r.get("report_month") == report_month]
    outcomes_by_name = {t.test_name: t for t in run_summary.test_outcomes}

    exclusions_map: dict[str, float] = {}
    checks: list[DqCheckSnapshot] = []
    tracked_check_ids: set[str] = set()

    for row in month_rows:
        check_id = str(row["check_id"])
        observed = row.get("observed_value")
        if check_id in EXCLUSION_CHECK_IDS:
            exclusions_map[check_id] = float(observed or 0.0)
            continue

        tracked_check_ids.add(check_id)
        outcome = outcomes_by_name.get(check_id)
        sql_status_raw = str(row.get("status", "pass")).lower()
        month_status: Literal["pass", "warn", "fail", "error", "skipped"] = (
            sql_status_raw
            if sql_status_raw in ("pass", "warn", "fail", "error", "skipped")
            else "pass"
        )  # type: ignore[assignment]
        failing_rows = int(row.get("failing_rows") or 0)

        # Keep quantitative checks strictly month-scoped: attach failures_relation only
        # when this month's SQL check is actually in warn/fail/error state.
        if month_status in ("warn", "fail", "error"):
            failures_relation = (
                outcome.failures_relation
                if outcome is not None and outcome.failures_relation
                else f"dq_failures.{check_id}"
            )
        else:
            failures_relation = None

        checks.append(
            DqCheckSnapshot(
                check_id=check_id,
                category=str(row.get("category", "reconciliation")),
                severity_configured=str(row.get("severity_configured", "warn")),
                status=month_status,
                observed_value=float(observed) if observed is not None else None,
                threshold_value=(
                    float(row["threshold_value"])
                    if row.get("threshold_value") is not None
                    else None
                ),
                failing_rows=failing_rows,
                failures_relation=failures_relation,
                description=str(row.get("description", check_id)),
            )
        )

    exclusions = DqExclusionsSnapshot(
        voided_orders=int(round(exclusions_map.get("voided_orders", 0.0))),
        pending_orders=int(round(exclusions_map.get("pending_orders", 0.0))),
        null_customer_key_orders=int(round(exclusions_map.get("null_customer_key_orders", 0.0))),
        direct_or_organic_share=float(exclusions_map.get("direct_or_organic_share", 0.0)),
        meta_sentinel_cells=int(round(exclusions_map.get("meta_sentinel_cells", 0.0))),
    )

    # Month-scoped quantitative counts + untracked global dbt test outcomes.
    # Structural global errors (models_failed or non-monthly dbt error tests) always fail overall.
    untracked_outcomes = [
        t for t in run_summary.test_outcomes if t.test_name not in tracked_check_ids
    ]
    month_warn_count = sum(1 for c in checks if c.status == "warn")
    month_error_count = sum(1 for c in checks if c.status in ("fail", "error"))
    untracked_warn_count = sum(1 for t in untracked_outcomes if t.status == "warn")
    untracked_error_count = sum(1 for t in untracked_outcomes if t.status in ("fail", "error"))

    warn_count = month_warn_count + untracked_warn_count
    error_count = month_error_count + untracked_error_count
    skipped_count = run_summary.skipped_count
    total_tests = len(run_summary.test_outcomes)
    pass_count = max(0, total_tests - warn_count - error_count - skipped_count)

    overall_status: Literal["pass", "warn", "error"]
    if error_count > 0 or run_summary.error_count > 0 or run_summary.models_failed > 0:
        overall_status = "error"
    elif warn_count > 0:
        overall_status = "warn"
    else:
        overall_status = "pass"

    return DqScorecardSnapshot(
        overall_status=overall_status,
        pass_count=pass_count,
        warn_count=warn_count,
        error_count=error_count,
        skipped_count=skipped_count,
        global_warn_count=run_summary.warn_count,
        global_error_count=run_summary.error_count,
        checks=sorted(checks, key=lambda c: c.check_id),
        exclusions=exclusions,
    )


class ParquetMartReader:
    """Loads exported Parquet marts into :class:`MartSnapshot` (zero DuckDB coupling)."""

    def load(
        self,
        workspace: ClientWorkspace,
        month: str,
        *,
        run_summary: DbtRunSummary | None = None,
    ) -> MartSnapshot:
        resolved_summary = (
            parse_run_results(workspace.dbt_target_dir / "run_results.json")
            if run_summary is None
            else run_summary
        )

        mart_hashes: dict[str, str] = {}
        mart_data: dict[str, list[dict[str, Any]]] = {}
        for name in MART_NAMES:
            parquet_path = workspace.parquet_marts_dir / f"{name}.parquet"
            mart_data[name] = _read_parquet_rows(parquet_path)
            mart_hashes[name] = _sha256_file(parquet_path)

        monthly_kpis = sorted(mart_data["mart_monthly_kpis"], key=lambda r: r["report_month"])
        channel_matrix = sorted(
            mart_data["mart_channel_matrix"],
            key=lambda r: (r["report_month"], r["channel"]),
        )
        meta_campaigns = sorted(
            [r for r in mart_data["mart_meta_campaigns"] if r["report_month"] == month],
            key=lambda r: (int(r.get("spend_rank") or 9999), str(r["campaign_id"])),
        )
        google_campaigns = sorted(
            [r for r in mart_data["mart_google_campaigns"] if r["report_month"] == month],
            key=lambda r: (-float(r.get("spend") or 0.0), str(r["campaign_id"])),
        )
        product_refund_health = sorted(
            [r for r in mart_data["mart_product_refund_health"] if r["report_month"] == month],
            key=lambda r: (-float(r.get("line_item_net") or 0.0), str(r["sku"])),
        )
        dq = _merge_dq_scorecard(mart_data["mart_dq_scorecard"], month, resolved_summary)

        manifest_sha = _sha256_file(workspace.manifest_path)
        provenance = MartProvenance(
            manifest_path=workspace.relative(workspace.manifest_path),
            manifest_sha256=manifest_sha,
            dbt_invocation_id=resolved_summary.invocation_id,
            marts_exported_at=resolved_summary.generated_at,
            mart_sha256=mart_hashes,
        )

        return MartSnapshot(
            client_slug=workspace.client_slug,
            report_month=month,
            prior_month=_prior_month(month),
            monthly_kpis=monthly_kpis,
            channel_matrix=channel_matrix,
            meta_campaigns=meta_campaigns,
            google_campaigns=google_campaigns,
            product_refund_health=product_refund_health,
            dq=dq,
            provenance=provenance,
        )
