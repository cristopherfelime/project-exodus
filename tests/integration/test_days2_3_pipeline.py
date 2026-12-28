"""End-to-end Days 2-3 pipeline integration tests (CLI, hard gates, and isolation)."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from typer.testing import CliRunner

from exodus.cli import app
from exodus.config import ClientWorkspace
from exodus.demo import generate_demo_client
from exodus.ingest import ingest_client
from exodus.warehouse import DbtRunError, run_dbt_build

runner = CliRunner()


def test_cli_end_to_end_demo_pipeline(tmp_path: Path) -> None:
    gen_res = runner.invoke(
        app, ["generate-demo", "--clients-root", str(tmp_path), "--client", "demo"]
    )
    assert gen_res.exit_code == 0, gen_res.output

    ing_res = runner.invoke(app, ["ingest", "--clients-root", str(tmp_path), "--client", "demo"])
    assert ing_res.exit_code == 0, ing_res.output

    run_res = runner.invoke(
        app,
        [
            "run",
            "--clients-root",
            str(tmp_path),
            "--client",
            "demo",
            "--month",
            "2026-11",
            "--skip-ingest",
        ],
    )
    assert run_res.exit_code == 0, run_res.output
    assert "warn=2 error=0" in run_res.output
    assert "Blended MER=" in run_res.output

    # Verify per-client runtime artifacts landed strictly inside tmp_path/demo/
    assert (tmp_path / "demo" / "warehouse" / "demo.duckdb").is_file()
    assert (tmp_path / "demo" / "warehouse" / "dbt_target" / "run_results.json").is_file()
    assert (tmp_path / "demo" / "parquet" / "marts" / "mart_monthly_kpis.parquet").is_file()


def test_hard_gate_blocks_on_refund_exceeding_total(tmp_path: Path) -> None:
    workspace = ClientWorkspace("demo", tmp_path)
    generate_demo_client(workspace)

    # Corrupt first valid order row so Refunded Amount exceeds Total (triggers DQ-09 error)
    shopify_path = workspace.shopify_orders_csv
    with shopify_path.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
        fieldnames = list(rows[0].keys())

    for row in rows:
        if row.get("Total") and row.get("Financial Status") == "paid":
            row["Refunded Amount"] = f"{float(row['Total']) + 500.0:.2f}"
            break

    with shopify_path.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

    ingest_client(workspace)

    with pytest.raises(DbtRunError, match="assert_refund_not_exceeding_total"):
        run_dbt_build(workspace, report_month="2026-11")
