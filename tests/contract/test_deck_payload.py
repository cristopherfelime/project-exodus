"""End-to-end contract from generated CSVs through the serialized deck."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from exodus.config import ClientWorkspace, load_brand_config
from exodus.demo import generate_demo_client
from exodus.ingest import ingest_client
from exodus.marts import ParquetMartReader
from exodus.narrative import DeterministicRuleEngine, verify_numeric_fidelity
from exodus.payload import DeckPayload, build_deck_payload
from exodus.payload.models import EXACT_SLIDE_TITLES
from exodus.warehouse import run_dbt_build


def test_real_decks(tmp_path: Path):
    workspace = ClientWorkspace("demo", tmp_path)
    generate_demo_client(workspace)
    ingest_client(workspace)
    run_dbt_build(workspace, report_month="2026-11")
    brand = load_brand_config(workspace)
    env = {"SOURCE_DATE_EPOCH": "1796083200"}
    for month in ("2026-11", "2026-10"):
        snapshot = ParquetMartReader().load(workspace, month)

        def build(snapshot=snapshot):
            narrative = DeterministicRuleEngine().compose(snapshot, brand)
            assert verify_numeric_fidelity(narrative, snapshot, brand) == []
            return build_deck_payload(snapshot, narrative, brand, env=env)

        deck = build()
        raw = deck.to_deterministic_json()
        assert raw.encode() == build().to_deterministic_json().encode()
        assert DeckPayload.model_validate_json(raw) == deck
        assert deck.schema_version == "1.0.0"
        assert deck.generated_at.timestamp() == 1796083200
        assert deck.generated_at.tzinfo.key == brand.reporting_timezone
        nov = month == "2026-11"
        assert deck.report_period.end_date.day == (30 if nov else 31)
        assert deck.report_period.label == ("November 2026" if nov else "October 2026")
        assert [s.title for s in deck.slides] == list(EXACT_SLIDE_TITLES.values())
        assert [s.footnote_ids for s in deck.slides] == [
            [],
            [],
            ["fn_order_date_cohort"],
            ["fn_overlap_ratio"],
            ["fn_meta_attribution"],
            ["fn_google_attribution"],
            ["fn_order_date_cohort", "fn_sku_refund_allocation"],
            ["fn_dq_persistence"],
        ]
        _, summary, finance, channels, meta, google, product, _ = deck.slides
        assert [k.key for k in summary.kpis] == [
            "blended_mer",
            "blended_ncac",
            "refund_rate_cohort",
            "overlap_ratio",
        ]
        assert summary.overall_rag == ("red" if nov else "green")
        assert [k.rag for k in summary.kpis] == (
            ["red", "green", "red", "amber"] if nov else ["green"] * 4
        )
        for chart in (finance.chart, meta.chart):
            assert chart.engine == "matplotlib_300dpi"
            assert len(chart.categories) == 12 and chart.categories[-1] == month
            assert [s.kind for s in chart.series] == ["bar", "line"]
            assert chart.series[1].axis == "secondary"
        assert finance.chart.reference_line == brand.targets.target_mer
        assert meta.chart.reference_line == brand.break_even_roas
        assert [r["channel"] for r in channels.table.rows] == ["Meta", "Google", "Total"]
        assert len(meta.table.rows) <= 5
        assert google.chart.engine == "native_pptx"
        assert google.chart.categories == ["Brand", "Non-Brand", "Shopping", "PMax"]
        assert google.table.highlight_row_keys == ["Total"]
        assert [r["segment"] for r in google.table.rows] == [*google.chart.categories, "Total"]
        campaigns = [
            r for r in snapshot.google_campaigns if r["segment"] in google.chart.categories
        ]
        spend = sum(r["spend"] for r in campaigns)
        revenue = sum(r["platform_revenue"] for r in campaigns)
        clicks = sum(r["clicks"] for r in campaigns)
        assert google.table.rows[-1] == {
            "segment": "Total",
            "spend": round(spend, 6),
            "conv_value": round(revenue, 6),
            "platform_roas": round(revenue / spend, 6),
            "cpc": round(spend / clicks, 6),
        }
        rows = [r for r in snapshot.google_campaigns if r["segment"] == "Non-Brand"]
        assert google.chart.series[0].values[1] == round(
            sum(r["platform_revenue"] for r in rows) / sum(r["spend"] for r in rows), 6
        )
        assert len(product.sku_table.rows) == 8
        notes = {n.footnote_id: n.text for n in deck.footnotes}
        contract = (Path(__file__).parents[2] / "docs/DATA_CONTRACTS.md").read_text(encoding="utf8")
        assert "> " + notes["fn_order_date_cohort"] + "\n" in contract
        assert ("over-attribution" if nov else "within expected range") in notes["fn_overlap_ratio"]
        dq = deck.data_quality.scorecard
        assert dq.overall_status == ("warn" if nov else "pass")
        assert dq.counts.warn == (2 if nov else 0)
        assert dq.counts.error == 0
        assert dq.exclusions.unmapped_revenue_share == next(
            c.observed for c in dq.checks if c.check_id == "assert_unmapped_revenue_share"
        )
        for phrase in (
            "store_failures: true",
            "dq_failures",
            "demo.duckdb",
            f"{dq.counts.pass_count} passed",
            f"{dq.counts.warn} warnings",
            "0 errors",
        ):
            assert phrase in notes["fn_dq_persistence"]
        if nov:
            assert "SB-SERUM-01" in product.sku_table.highlight_row_keys
            assert "SB-SERUM-01" in product.callout.text
            assert {a.alert_id for a in deck.data_quality.alerts} == {
                "refund_rate_sku_spike",
                "refund_rate_daily_spike",
                "overlap_ratio_high",
            }
        else:
            assert not deck.data_quality.alerts
        bad = deck.model_dump()
        bad["narrative"]["wins"] = ["test" + "@" + "example.invalid"]
        with pytest.raises(ValidationError, match="Email-like PII"):
            DeckPayload.model_validate(bad)
