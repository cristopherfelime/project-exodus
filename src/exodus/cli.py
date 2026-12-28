"""Project Exodus command-line interface (``exodus``)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import typer

from exodus.config import ClientWorkspace, load_brand_config
from exodus.demo import DEFAULT_DEMO_SEED, generate_demo_client
from exodus.ingest import ingest_client
from exodus.marts import ParquetMartReader
from exodus.narrative import ByokLlmNarrativeAdapter, DeterministicRuleEngine
from exodus.payload import DeckPayload, build_deck_payload
from exodus.qa import (
    QaConversionError,
    VisualQaError,
    assert_visual_qa_passed,
    export_pptx_to_pngs,
    verify_slide_pngs,
)
from exodus.render import FontUnavailableError, PptxRenderer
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


def _default_payload_path(workspace: ClientWorkspace, report_month: str) -> Path:
    return workspace.output_dir / f"deck_payload_{report_month}.json"


def _default_deck_path(
    workspace: ClientWorkspace, report_month: str, filename_template: str
) -> Path:
    name = filename_template.format(client_slug=workspace.client_slug, report_month=report_month)
    return workspace.output_dir / name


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
            help="Narrative engine: 'rules' (default, $0 deterministic) or 'llm' (optional BYOK).",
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
    """Run DuckDB/dbt medallion build, narrative engine, and emit DeckPayload v1.0.0 JSON."""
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
    engine = ByokLlmNarrativeAdapter() if narrative == "llm" else DeterministicRuleEngine()
    narrative_payload = engine.compose(snapshot, brand)
    deck_payload = build_deck_payload(snapshot, narrative_payload, brand)

    payload_path = _default_payload_path(workspace, report_month)
    deck_payload.write_json(payload_path)

    kpis = next((row for row in snapshot.monthly_kpis if row["report_month"] == report_month), None)
    typer.echo(
        f"dbt build complete for client={client} month={report_month} "
        f"(narrative={narrative_payload.engine}, fallback={narrative_payload.fallback_used}): "
        f"models={summary.models_passed} tests_pass={snapshot.dq.pass_count} "
        f"warn={snapshot.dq.warn_count} error={snapshot.dq.error_count}"
    )
    if kpis is not None:
        typer.echo(
            f"  Net Sales=${kpis['net_sales']:,.2f} | Ad Spend=${kpis['total_ad_spend']:,.2f} | "
            f"Blended MER={kpis['blended_mer']:.2f}x | Overlap={kpis['overlap_ratio']:.2f}x | "
            f"Refund Rate={kpis['refund_rate_cohort'] * 100:.2f}%"
        )
    typer.echo(f"  DeckPayload v{deck_payload.schema_version} -> {payload_path}")


@app.command("render")
def render_cmd(
    clients_root: ClientsRootOpt = None,
    client: ClientSlugOpt = "demo",
    month: MonthOpt = None,
    payload_path: Annotated[
        Path | None,
        typer.Option("--payload", help="Optional explicit DeckPayload JSON path."),
    ] = None,
    output_path: Annotated[
        Path | None,
        typer.Option("--output", help="Optional explicit output .pptx path."),
    ] = None,
    strict_fonts: Annotated[
        bool,
        typer.Option(
            "--strict-fonts",
            help="Fail if neither Carlito nor Liberation Sans is installed for Matplotlib.",
        ),
    ] = False,
) -> None:
    """Render validated DeckPayload v1.0.0 into an editable 8-slide .pptx (zero DuckDB)."""
    workspace = ClientWorkspace(client, clients_root)
    workspace.enforce_git_boundary()
    brand = load_brand_config(workspace)
    report_month = month or brand.reporting.default_report_month

    resolved_payload_path = payload_path or _default_payload_path(workspace, report_month)
    if not resolved_payload_path.is_file():
        typer.echo(
            f"ERROR: DeckPayload not found at {resolved_payload_path}. Run `exodus run` first.",
            err=True,
        )
        raise typer.Exit(code=1)

    resolved_output_path = output_path or _default_deck_path(
        workspace, report_month, brand.output.deck_filename
    )

    payload = DeckPayload.read_json(resolved_payload_path)
    try:
        result = PptxRenderer(strict_fonts=strict_fonts).render(
            payload, resolved_output_path, assets_dir=workspace.client_dir
        )
    except (FontUnavailableError, ValueError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    typer.echo(
        f"Rendered {result.slide_count}-slide {result.format} deck -> {result.output_path} "
        f"(font={result.font_used}, charts={len(result.chart_assets)})"
    )


@app.command("qa-png")
def qa_png_cmd(
    clients_root: ClientsRootOpt = None,
    client: ClientSlugOpt = "demo",
    month: MonthOpt = None,
    dpi: Annotated[int, typer.Option("--dpi", help="PNG export DPI (default 150).")] = 150,
    keep_pdf: Annotated[
        bool, typer.Option("--keep-pdf", help="Retain intermediate LibreOffice PDF.")
    ] = False,
    require_carlito: Annotated[
        bool,
        typer.Option(
            "--require-carlito",
            help="Fail visual QA if Carlito font is not embedded in exported PDF.",
        ),
    ] = False,
) -> None:
    """Convert rendered .pptx to 150-DPI slide PNGs via isolated headless LibreOffice."""
    workspace = ClientWorkspace(client, clients_root)
    workspace.enforce_git_boundary()
    brand = load_brand_config(workspace)
    report_month = month or brand.reporting.default_report_month
    pptx_path = _default_deck_path(workspace, report_month, brand.output.deck_filename)

    if not pptx_path.is_file():
        typer.echo(
            f"ERROR: Rendered deck not found at {pptx_path}. Run `exodus render` first.",
            err=True,
        )
        raise typer.Exit(code=1)

    try:
        export = export_pptx_to_pngs(pptx_path, workspace.slides_dir, dpi=dpi, keep_pdf=keep_pdf)
        expected_w = int(round(13.3333333 * dpi))
        expected_h = int(round(7.5 * dpi))
        report = verify_slide_pngs(
            export.png_paths,
            expected_count=8,
            expected_width=expected_w,
            expected_height=expected_h,
            fonts_detected=export.fonts_detected,
            require_carlito=require_carlito,
        )
        assert_visual_qa_passed(report)
    except (QaConversionError, VisualQaError) as exc:
        typer.echo(f"ERROR: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    fonts_label = ", ".join(export.fonts_detected[:6]) if export.fonts_detected else "none parsed"
    typer.echo(
        f"Visual QA passed: {report.slide_count}/8 PNGs verified in {workspace.slides_dir} "
        f"(dpi={dpi}, fonts=[{fonts_label}])"
    )
