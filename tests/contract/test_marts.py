"""Contract tests for exported Parquet marts, zero-PII enforcement, and DQ scorecard merging."""

from __future__ import annotations

import ast
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from exodus.config import ClientWorkspace
from exodus.demo import generate_demo_client
from exodus.ingest import ingest_client
from exodus.marts import MART_NAMES, ParquetMartReader
from exodus.warehouse import run_dbt_build

FORBIDDEN_MART_COLUMNS: frozenset[str] = frozenset(
    {
        "email",
        "customer_email",
        "customer_key",
        "phone",
        "address",
        "shipping_address1",
        "billing_name",
    }
)


@pytest.fixture(scope="module")
def built_demo_workspace(tmp_path_factory: pytest.TempPathFactory) -> ClientWorkspace:
    root = tmp_path_factory.mktemp("exodus_marts")
    workspace = ClientWorkspace("demo", root)
    generate_demo_client(workspace)
    ingest_client(workspace)
    run_dbt_build(workspace, report_month="2026-11")
    return workspace


def test_mart_reader_does_not_import_duckdb() -> None:
    """Presentation mart reader must consume Parquet only, never DuckDB."""
    reader_path = Path(__file__).resolve().parents[2] / "src" / "exodus" / "marts" / "reader.py"
    tree = ast.parse(reader_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert "duckdb" not in imported
    assert "dbt" not in imported


def test_all_six_mart_parquets_exist_and_have_zero_pii(
    built_demo_workspace: ClientWorkspace,
) -> None:
    for name in MART_NAMES:
        parquet_path = built_demo_workspace.parquet_marts_dir / f"{name}.parquet"
        assert parquet_path.is_file(), f"Missing exported mart Parquet: {name}"
        schema = pq.read_schema(parquet_path)
        cols_lower = {field.lower() for field in schema.names}
        overlap = cols_lower & FORBIDDEN_MART_COLUMNS
        assert not overlap, f"Forbidden PII column(s) found in {name}: {overlap}"


def test_mart_snapshot_and_dq_scorecard_contract(built_demo_workspace: ClientWorkspace) -> None:
    snapshot = ParquetMartReader().load(built_demo_workspace, "2026-11")

    assert snapshot.client_slug == "demo"
    assert snapshot.report_month == "2026-11"
    assert snapshot.prior_month == "2026-10"
    assert len(snapshot.monthly_kpis) == 12
    assert len(snapshot.channel_matrix) == 24
    assert len(snapshot.meta_campaigns) == 4
    assert len(snapshot.google_campaigns) == 5
    assert len(snapshot.product_refund_health) == 9

    # DQ scorecard must report 0 errors and exactly the 2 calibrated warnings for 2026-11
    assert snapshot.dq.overall_status == "warn"
    assert snapshot.dq.error_count == 0
    assert snapshot.dq.warn_count == 2
    assert snapshot.dq.global_warn_count == 2
    assert snapshot.dq.global_error_count == 0
    warned_ids = {c.check_id for c in snapshot.dq.checks if c.status == "warn"}
    assert warned_ids == {"assert_overlap_ratio_warn", "assert_refund_rate_warn"}
    for check in snapshot.dq.checks:
        if check.status == "pass":
            assert check.failures_relation is None
        elif check.status == "warn":
            assert check.failures_relation == f"dq_failures.{check.check_id}"

    # Exclusions & provenance populated
    assert snapshot.dq.exclusions.voided_orders > 0
    assert snapshot.dq.exclusions.pending_orders > 0
    assert 0.0 < snapshot.dq.exclusions.direct_or_organic_share < 0.5
    assert len(snapshot.provenance.manifest_sha256) == 64
    assert set(snapshot.provenance.mart_sha256.keys()) == set(MART_NAMES)


def test_clean_month_does_not_inherit_flagship_warnings(
    built_demo_workspace: ClientWorkspace,
) -> None:
    """Loading 2026-10 must stay month-scoped and never bleed 2026-11 warnings."""
    oct_snapshot = ParquetMartReader().load(built_demo_workspace, "2026-10")

    assert oct_snapshot.report_month == "2026-10"
    assert oct_snapshot.prior_month == "2026-09"
    assert oct_snapshot.dq.overall_status == "pass"
    assert oct_snapshot.dq.warn_count == 0
    assert oct_snapshot.dq.error_count == 0
    assert oct_snapshot.dq.global_warn_count == 2
    assert oct_snapshot.dq.global_error_count == 0
    assert [c.check_id for c in oct_snapshot.dq.checks if c.status != "pass"] == []
    assert all(c.failures_relation is None for c in oct_snapshot.dq.checks)


def test_november_2026_calibration_bands_in_marts(built_demo_workspace: ClientWorkspace) -> None:
    snapshot = ParquetMartReader().load(built_demo_workspace, "2026-11")
    by_month = {row["report_month"]: row for row in snapshot.monthly_kpis}

    oct_row = by_month["2026-10"]
    nov_row = by_month["2026-11"]

    # Monthly volume & spend tolerances
    assert 2487 <= oct_row["valid_orders"] <= 2749
    assert 3906 <= nov_row["valid_orders"] <= 4318
    assert 51022.0 <= oct_row["total_ad_spend"] <= 54178.0
    assert 89628.0 <= nov_row["total_ad_spend"] <= 95172.0

    # Anomaly A1: cohort refund rate spike
    assert 0.035 <= oct_row["refund_rate_cohort"] <= 0.050
    assert 0.094 <= nov_row["refund_rate_cohort"] <= 0.102

    # Anomaly A3: cross-channel overlap ratio
    assert 1.28 <= oct_row["overlap_ratio"] <= 1.34
    assert 1.58 <= nov_row["overlap_ratio"] <= 1.66

    # Anomaly A4: BFCM MER compression
    assert oct_row["blended_mer"] >= 3.00
    assert 2.55 <= nov_row["blended_mer"] <= 2.88

    # Hero SKU SB-SERUM-01 drives refund spike
    by_sku = {row["sku"]: row for row in snapshot.product_refund_health}
    assert by_sku["SB-SERUM-01"]["refund_rate_cohort"] >= 0.18
    assert by_sku["SB-MOIST-01"]["refund_rate_cohort"] <= 0.07
