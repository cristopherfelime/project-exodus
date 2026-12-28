"""Project Exodus command-line interface (``exodus``)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import typer

from exodus.config import ClientWorkspace, load_brand_config
from exodus.demo import DEFAULT_DEMO_SEED, generate_demo_client
from exodus.ingest import ingest_client
from exodus.marts import ParquetMartReader
from exodus.warehouse import DbtRunError, run_dbt_build

app = typer.Typer(
    name="exodus",
    help="White-label monthly DTC agency reporting pipeline.",
    no_args_is_help=True,
)

ClientsRootOpt = Annotated[
    Path | None,
    typer.Option(
        "--clients-root",
        help="Clients root directory (default: EXODUS_CLIENTS_ROOT or ./clients).",
    ),
]
ClientSlugOpt = Annotated[
    str,
    typer.Option("--client", help="Target client_slug (default: demo)."),
]
MonthOpt = Annotated[
    str | None,
    typer.Option(
        "--month",
        help="Reporting month YYYY-MM (defaults to brand.yaml default_report_month).",
    ),
]


@app.command("generate-demo")
def generate_demo_cmd(
    clients_root: ClientsRootOpt = None,
    client: ClientSlugOpt = "demo",
    seed: Annotated[
        int, typer.Option("--seed", help="Deterministic PRNG seed.")
    ] = DEFAULT_DEMO_SEED,
) -> None:
    """Generate the deterministic 12-month synthetic demo dataset with planted warts."""
    workspace = ClientWorkspace(client, clients_root)
    checksums = generate_demo_client(workspace, seed=seed)
    typer.echo(f"Generated demo workspace at {workspace.client_dir} (seed={seed}):")
    for rel_path, digest in sorted(checksums.items()):
        typer.echo(f"  {rel_path}: {digest[:16]}...")


@app.command("ingest")
def ingest_cmd(
    clients_root: ClientsRootOpt = None,
    client: ClientSlugOpt = "demo",
) -> None:
    """Normalize raw CSVs into canonical Parquet and emit _ingest_manifest.json."""
    workspace = ClientWorkspace(client, clients_root)
    manifest = ingest_client(workspace)
    typer.echo(f"Ingested client={manifest.client_slug} -> {workspace.manifest_path}")
    typer.echo(
        f"  shopify={manifest.sources.shopify_orders.rows_emitted} "
        f"meta={manifest.sources.meta_ads.rows_emitted} "
        f"google={manifest.sources.google_ads.rows_emitted} "
        f"utm_map={manifest.sources.campaign_utm_map.rows_emitted}"
    )


@app.command("run")
def run_cmd(
    clients_root: ClientsRootOpt = None,
    client: ClientSlugOpt = "demo",
    month: MonthOpt = None,
    narrative: Annotated[
        Literal["rules", "llm"],
        typer.Option(
            "--narrative",
            help="Narrative mode (rules default; llm BYOK wired in Days 4-5).",
        ),
    ] = "rules",
    skip_ingest: Annotated[
        bool,
        typer.Option(
            "--skip-ingest",
            help="Reuse existing parquet/raw/ instead of running ingest first.",
        ),
    ] = False,
) -> None:
    """Run ingest (unless --skip-ingest), DuckDB/dbt medallion build, and Parquet mart snapshot."""
    workspace = ClientWorkspace(client, clients_root)
    workspace.enforce_git_boundary()
    brand = load_brand_config(workspace)
    report_month = month or brand.reporting.default_report_month

    if not skip_ingest:
        ingest_client(workspace, brand=brand)

    try:
        summary = run_dbt_build(workspace, brand=brand, report_month=report_month)
    except DbtRunError as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    snapshot = ParquetMartReader().load(workspace, report_month, run_summary=summary)
    kpis = next((row for row in snapshot.monthly_kpis if row["report_month"] == report_month), None)
    typer.echo(
        f"dbt build complete for client={client} month={report_month} "
        f"(narrative={narrative}): "
        f"models={summary.models_passed} tests_pass={summary.pass_count} "
        f"warn={summary.warn_count} error={summary.error_count}"
    )
    if kpis is not None:
        typer.echo(
            f"  Net Sales=${kpis['net_sales']:,.2f} | Ad Spend=${kpis['total_ad_spend']:,.2f} | "
            f"Blended MER={kpis['blended_mer']:.2f}x | Overlap={kpis['overlap_ratio']:.2f}x | "
            f"Refund Rate={kpis['refund_rate_cohort'] * 100:.2f}%"
        )


@app.command("render")
def render_cmd(
    clients_root: ClientsRootOpt = None,
    client: ClientSlugOpt = "demo",
    month: MonthOpt = None,
) -> None:
    """Render DeckPayload v1.0.0 into an editable 8-slide .pptx (planned for Days 4-5)."""
    _ = (clients_root, client, month)
    typer.echo("exodus render is scheduled for Days 4-5 (PptxRenderer + Matplotlib).", err=True)
    raise typer.Exit(code=2)


@app.command("qa-png")
def qa_png_cmd(
    clients_root: ClientsRootOpt = None,
    client: ClientSlugOpt = "demo",
    month: MonthOpt = None,
) -> None:
    """Export rendered .pptx to 150-DPI PNGs via isolated LibreOffice (planned Days 4-5)."""
    _ = (clients_root, client, month)
    typer.echo(
        "exodus qa-png is scheduled for Days 4-5 (isolated LibreOffice visual QA).", err=True
    )
    raise typer.Exit(code=2)
