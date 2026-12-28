"""End-to-end Days 4-5 integration tests: CLI run -> golden DeckPayload -> PptxRenderer."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from lxml import etree
from pptx import Presentation
from typer.testing import CliRunner

from exodus.cli import app
from exodus.payload import DeckPayload

runner = CliRunner()

GOLDEN_PAYLOAD_PATH = Path(__file__).resolve().parents[1] / "golden" / "deck_payload_2026-11.json"
GOLDEN_EPOCH = "1796133600"  # 2026-12-01T09:00:00-05:00


def _strip_volatile_provenance(data: dict) -> dict:
    """Remove per-run UUID/timestamp fields while keeping every KPI, chart, and narrative byte."""
    cleaned = json.loads(json.dumps(data))
    ref = cleaned.get("source_manifest_ref", {})
    ref["dbt_invocation_id"] = "<normalized>"
    ref["marts_exported_at"] = "<normalized>"
    ref["sha256"] = "<normalized>"
    return cleaned


def test_full_cli_pipeline_matches_golden_and_renders_valid_pptx(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", GOLDEN_EPOCH)

    gen = runner.invoke(app, ["generate-demo", "--clients-root", str(tmp_path), "--client", "demo"])
    assert gen.exit_code == 0, gen.output

    ing = runner.invoke(app, ["ingest", "--clients-root", str(tmp_path), "--client", "demo"])
    assert ing.exit_code == 0, ing.output

    run = runner.invoke(
        app,
        [
            "run",
            "--clients-root",
            str(tmp_path),
            "--client",
            "demo",
            "--month",
            "2026-11",
            "--narrative",
            "rules",
            "--skip-ingest",
        ],
    )
    assert run.exit_code == 0, run.output
    assert "DeckPayload v1.0.0" in run.output

    payload_path = tmp_path / "demo" / "output" / "deck_payload_2026-11.json"
    assert payload_path.is_file()
    payload = DeckPayload.read_json(payload_path)
    assert payload.schema_version == "1.0.0"
    assert payload.narrative.engine == "rules"
    assert payload.narrative.fallback_used is False

    # Compare against committed golden snapshot (ignoring only invocation UUID/timestamp)
    assert GOLDEN_PAYLOAD_PATH.is_file(), f"Missing golden snapshot at {GOLDEN_PAYLOAD_PATH}"
    golden = json.loads(GOLDEN_PAYLOAD_PATH.read_text(encoding="utf-8"))
    actual = json.loads(payload_path.read_text(encoding="utf-8"))
    assert _strip_volatile_provenance(actual) == _strip_volatile_provenance(golden)

    # Render .pptx purely from DeckPayload JSON
    rend = runner.invoke(
        app,
        [
            "render",
            "--clients-root",
            str(tmp_path),
            "--client",
            "demo",
            "--month",
            "2026-11",
        ],
    )
    assert rend.exit_code == 0, rend.output

    pptx_path = tmp_path / "demo" / "output" / "demo_2026-11.pptx"
    assert pptx_path.is_file()
    prs = Presentation(str(pptx_path))
    assert len(prs.slides) == 8
    google = prs.slides[5]
    table = next(shape.table for shape in google.shapes if shape.has_table)
    assert len(table.rows) == 6
    assert table.cell(5, 0).text == "Total"
    assert any("not deduplicated against Meta" in s.text for s in google.shapes if s.has_text_frame)
    dq = prs.slides[7]
    checks = [s.table for s in dq.shapes if s.has_table][-1]
    values = {row.cells[0].text: [cell.text for cell in row.cells] for row in checks.rows}
    assert values["Refund vs order total cap"][2:] == ["$0.00 excess", "<= $0.00"]
    assert "Cross-channel overlap ratio" in values
    assert any("assert_overlap_ratio_warn" in s.text for s in dq.shapes if s.has_text_frame)

    # Verify Slide 6 native OOXML chart cache exists in real rendered demo deck
    with zipfile.ZipFile(pptx_path, "r") as zf:
        chart_xml = zf.read("ppt/charts/chart1.xml")
    root = etree.fromstring(chart_xml)
    ns = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}
    cats = [el.text for el in root.findall(".//c:cat//c:strCache/c:pt/c:v", ns)]
    vals = [float(el.text) for el in root.findall(".//c:val//c:numCache/c:pt/c:v", ns)]
    assert cats == ["Brand", "Non-Brand", "Shopping", "PMax"]
    assert len(vals) == 4 and all(v > 0 for v in vals)


def test_cli_llm_mode_without_api_key_falls_back_cleanly(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", GOLDEN_EPOCH)
    monkeypatch.delenv("EXODUS_LLM_API_KEY", raising=False)

    assert (
        runner.invoke(
            app, ["generate-demo", "--clients-root", str(tmp_path), "--client", "demo"]
        ).exit_code
        == 0
    )
    run = runner.invoke(
        app,
        [
            "run",
            "--clients-root",
            str(tmp_path),
            "--client",
            "demo",
            "--month",
            "2026-11",
            "--narrative",
            "llm",
        ],
    )
    assert run.exit_code == 0, run.output
    assert "fallback=True" in run.output

    payload = DeckPayload.read_json(tmp_path / "demo" / "output" / "deck_payload_2026-11.json")
    assert payload.narrative.fallback_used is True
    assert payload.narrative.fallback_reason == "Missing API key"
