"""Programmatic per-client ``dbt build`` runner with advisory lock isolation."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from dbt.cli.main import dbtRunner

from exodus.config.brand import BrandConfig, load_brand_config
from exodus.config.workspace import CLIENTS_ROOT_ENV, ClientWorkspace
from exodus.warehouse.run_results import DbtRunSummary, parse_run_results

CLIENT_SLUG_ENV = "EXODUS_CLIENT_SLUG"


class DbtRunError(RuntimeError):
    """Raised when ``dbt build`` fails or an error-severity DQ test fails."""

    def __init__(self, message: str, *, summary: DbtRunSummary | None = None) -> None:
        super().__init__(message)
        self.summary = summary


def find_dbt_project_dir(start: Path | None = None) -> Path:
    """Locate the repository's ``dbt/`` directory containing ``dbt_project.yml``."""
    candidates: list[Path] = []
    if start is not None:
        candidates.append(start)
    # Package installed editable in <repo>/src/exodus/warehouse/dbt_runner.py
    repo_candidate = Path(__file__).resolve().parents[3] / "dbt"
    candidates.append(repo_candidate)
    candidates.append(Path.cwd() / "dbt")

    for candidate in candidates:
        if (candidate / "dbt_project.yml").is_file():
            return candidate.resolve()

    raise FileNotFoundError(
        "Could not locate dbt/dbt_project.yml; pass dbt_dir explicitly or run from repo root."
    )


@contextmanager
def _scoped_env(updates: dict[str, str]) -> Iterator[None]:
    previous = {key: os.environ.get(key) for key in updates}
    os.environ.update(updates)
    try:
        yield
    finally:
        for key, old_value in previous.items():
            if old_value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old_value


def run_dbt_build(
    workspace: ClientWorkspace,
    *,
    brand: BrandConfig | None = None,
    report_month: str | None = None,
    dbt_dir: Path | None = None,
    allow_dq_errors: bool = False,
) -> DbtRunSummary:
    """Run ``dbt build`` for ``workspace`` under its per-client lock and target directory.

    Exports mart Parquet snapshots via the dbt post-hook and parses
    ``warehouse/dbt_target/run_results.json``. Raises :class:`DbtRunError` if dbt fails
    or if any error-severity test fails (unless ``allow_dq_errors=True`` for debug).
    """
    workspace.enforce_git_boundary()
    workspace.ensure_runtime_dirs()
    resolved_brand = load_brand_config(workspace) if brand is None else brand
    resolved_dbt_dir = find_dbt_project_dir(dbt_dir)
    resolved_month = report_month or resolved_brand.reporting.default_report_month

    dbt_vars = {
        "exodus_clients_root": str(workspace.clients_root),
        "exodus_client_slug": workspace.client_slug,
        "exodus_report_month": resolved_month,
        "exodus_reporting_tz": resolved_brand.reporting_timezone,
        "exodus_brand_currency": resolved_brand.currency,
        "exodus_brand_terms": list(resolved_brand.attribution.brand_terms),
        "exodus_break_even_roas": resolved_brand.break_even_roas,
    }

    cli_args = [
        "build",
        "--project-dir",
        str(resolved_dbt_dir),
        "--profiles-dir",
        str(resolved_dbt_dir),
        "--target-path",
        str(workspace.dbt_target_dir),
        "--log-path",
        str(workspace.dbt_logs_dir),
        "--vars",
        json.dumps(dbt_vars, sort_keys=True),
    ]

    with (
        workspace.acquire_lock(),
        _scoped_env(
            {
                CLIENTS_ROOT_ENV: str(workspace.clients_root),
                CLIENT_SLUG_ENV: workspace.client_slug,
            }
        ),
    ):
        runner = dbtRunner()
        result = runner.invoke(cli_args)

    run_results_path = workspace.dbt_target_dir / "run_results.json"
    summary: DbtRunSummary | None = (
        parse_run_results(run_results_path) if run_results_path.is_file() else None
    )

    if result.exception is not None:
        raise DbtRunError(
            f"dbt build raised an exception for client {workspace.client_slug!r}: "
            f"{result.exception}",
            summary=summary,
        ) from result.exception

    if summary is None:
        raise DbtRunError(
            f"dbt build completed without writing {run_results_path} (success={result.success})."
        )

    if not allow_dq_errors and (not result.success or summary.overall_status == "error"):
        failed_tests = [
            f"{t.test_name} ({t.status}, failures={t.failures})"
            for t in summary.test_outcomes
            if t.status in ("fail", "error")
        ]
        detail = "; ".join(failed_tests) if failed_tests else "model execution failure"
        raise DbtRunError(
            f"dbt build failed hard gate for client {workspace.client_slug!r} "
            f"(models_failed={summary.models_failed}, test_errors={summary.error_count}): "
            f"{detail}",
            summary=summary,
        )

    return summary
