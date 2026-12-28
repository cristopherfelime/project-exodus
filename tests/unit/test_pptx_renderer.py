"""Unit & OOXML verification tests for the hybrid PptxRenderer (Days 4-5 Slice 4B)."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from exodus.payload.models import (
    EMAIL_LIKE_RE,
    EXACT_SLIDE_TITLES,
    ActionItem,
    ActionPlanDqSlide,
    AnomalyAlert,
    BrandAssets,
    CalloutBlock,
    ChannelMatrixSlide,
    ChartBlock,
    ChartSeries,
    ColumnSpec,
    DataQuality,
    DeckPayload,
    DqCheck,
    DqCounts,
    DqExclusions,
    DqScorecard,
    ExecutiveSummarySlide,
    FinancialHealthSlide,
    Footnote,
    GoogleDeepDiveSlide,
    ImpactBullet,
    KpiValue,
    MetaDeepDiveSlide,
    NarrativePayload,
    ProductRefundHealthSlide,
    ReportPeriod,
    SourceManifestRef,
    TableBlock,
    TitleSlide,
)
from exodus.render import (
    FontUnavailableError,
    PptxRenderer,
    configure_matplotlib_fonts,
)
from exodus.render import fonts as fonts_mod

_DRAWINGML_NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
_CHART_NS = {"c": "http://schemas.openxmlformats.org/drawingml/2006/chart"}
_EMOJI_RE = re.compile(
    "[\U0001f300-\U0001f9ff\U0001fa00-\U0001faff\u2600-\u27bf]",
    flags=re.UNICODE,
)


def _sample_deck_payload(
    *,
    client_logo_path: str | None = None,
    agency_logo_path: str | None = None,
    meta_platform_roas: float = 4.30,
) -> DeckPayload:
    """Build a realistic v1.0.0 DeckPayload matching DATA_CONTRACTS.md Sec 5.3."""
    est = timezone(timedelta(hours=-5))
    months = [
        "2025-12",
        "2026-01",
        "2026-02",
        "2026-03",
        "2026-04",
        "2026-05",
        "2026-06",
        "2026-07",
        "2026-08",
        "2026-09",
        "2026-10",
        "2026-11",
    ]
    return DeckPayload(
        schema_version="1.0.0",
        generated_at=datetime(2026, 12, 1, 9, 0, 0, tzinfo=est),
        client_slug="demo",
        report_period=ReportPeriod(
            month="2026-11",
            start_date=date(2026, 11, 1),
            end_date=date(2026, 11, 30),
            comparison_month="2026-10",
            comparison_type="mom",
            label="November 2026",
        ),
        brand=BrandAssets(
            client_name="Solstice Botanics",
            agency_name="Northstar Growth Studio",
            client_logo_path=client_logo_path,
            agency_logo_path=agency_logo_path,
            footer_text="Prepared by Northstar Growth Studio | Confidential",
            colors={
                "primary": "#1F3A5F",
                "secondary": "#E8A33D",
                "accent": "#3C8D7A",
                "background": "#FFFFFF",
                "text": "#1A1A1A",
                "muted": "#6B7280",
                "rag_green": "#2E7D32",
                "rag_amber": "#F9A825",
                "rag_red": "#C62828",
            },
            chart_palette=["#1F3A5F", "#E8A33D", "#3C8D7A", "#8E6C8A"],
            font_stack=["Carlito", "Liberation Sans", "Inter"],
        ),
        currency="USD",
        reporting_timezone="America/New_York",
        narrative=NarrativePayload(
            engine="rules",
            engine_version="rules-1.0.0",
            fallback_used=False,
            fallback_reason=None,
            overall_rag="amber",
            headline=(
                "BFCM lifted Net Sales 52.4% MoM, but a serum refund spike and heavier spend "
                "held Blended MER at 2.73x against a 3.00x target."
            ),
            impact_bullets=[
                ImpactBullet(
                    text="Net Sales reached $252,214 (+52.4% MoM) on 4,112 valid orders.",
                    metric_keys=["net_sales", "valid_orders"],
                    rag="green",
                ),
                ImpactBullet(
                    text=(
                        "Cohort refund rate rose to 9.8% from 4.2%, driven by SB-SERUM-01 "
                        "orders placed Nov 14-22."
                    ),
                    metric_keys=["refund_rate"],
                    rag="red",
                ),
                ImpactBullet(
                    text=(
                        "Platforms claim 1.62x Shopify Net Sales; budget decisions should "
                        "follow Blended MER, not Platform ROAS."
                    ),
                    metric_keys=["overlap_ratio", "blended_mer"],
                    rag="amber",
                ),
            ],
            wins=[
                "Blended nCAC of $34.10 beat the $38.00 target.",
                "Google Brand Search held 9.80x Platform ROAS through BFCM.",
            ],
            risks=[
                (
                    "SB-SERUM-01 allocated refund rate of 22.3% signals a product "
                    "or fulfillment issue."
                ),
                "Overlap Ratio above 1.50x overstates channel contribution.",
            ],
            slide_takeaways={
                "3": "Spend scaled faster than Net Sales, compressing MER 13.3% MoM.",
                "4": (
                    "Both channels clear 1.67x break-even on platform data; "
                    "Overlap Ratio flags 1.62x over-attribution."
                ),
                "5": "BFCM Serum Launch drove 31% of Meta spend at 4.62x Platform ROAS.",
                "6": "Non-Brand Search is the lowest-ROAS segment at 2.90x.",
                "7": "SB-SERUM-01 refunds account for 70% of November refund dollars.",
                "8": "0 errors, 2 warnings; both warnings correspond to known November anomalies.",
            },
            next_month_actions=[
                ActionItem(
                    priority=1,
                    action=(
                        "Pause SB-SERUM-01 prospecting until batch QA clears; shift budget "
                        "to Moisturizer and Kit creatives."
                    ),
                    owner="Northstar paid social",
                    metric_key="refund_rate",
                    target="< 6.0%",
                ),
                ActionItem(
                    priority=2,
                    action="Trim Non-Brand Search bids 15% and reallocate to Shopping.",
                    owner="Northstar search",
                    metric_key="blended_mer",
                    target=">= 3.00x",
                ),
                ActionItem(
                    priority=3,
                    action="Run a geo holdout on Meta retargeting to size true incremental lift.",
                    owner="Northstar analytics",
                    metric_key="overlap_ratio",
                    target="<= 1.50x",
                ),
            ],
        ),
        slides=[
            TitleSlide(
                slide_number=1,
                title=EXACT_SLIDE_TITLES[1],
                takeaway=None,
                footnote_ids=[],
                client_name="Solstice Botanics",
                agency_name="Northstar Growth Studio",
                period_label="November 2026",
                subtitle="Monthly Performance Review",
            ),
            ExecutiveSummarySlide(
                slide_number=2,
                title=EXACT_SLIDE_TITLES[2],
                takeaway=(
                    "BFCM lifted Net Sales 52.4% MoM, but a serum refund spike and heavier spend "
                    "held Blended MER at 2.73x against a 3.00x target."
                ),
                footnote_ids=[],
                overall_rag="amber",
                kpis=[
                    KpiValue(
                        key="blended_mer",
                        label="Blended MER",
                        value=2.7296,
                        unit="ratio",
                        format='0.00"x"',
                        prev_value=3.1470,
                        delta_pct=-0.1326,
                        target=3.0,
                        rag="amber",
                        direction="higher_better",
                    ),
                    KpiValue(
                        key="blended_ncac",
                        label="Blended nCAC",
                        value=34.10,
                        unit="currency",
                        format="$#,##0.00",
                        prev_value=34.16,
                        delta_pct=-0.0018,
                        target=38.0,
                        rag="green",
                        direction="lower_better",
                    ),
                    KpiValue(
                        key="refund_rate",
                        label="Refund Rate (Cohort)",
                        value=0.098,
                        unit="percent",
                        format="0.0%",
                        prev_value=0.042,
                        delta_pct=1.3333,
                        target=0.06,
                        rag="red",
                        direction="lower_better",
                    ),
                    KpiValue(
                        key="overlap_ratio",
                        label="Overlap Ratio",
                        value=1.6172,
                        unit="ratio",
                        format='0.00"x"',
                        prev_value=1.3109,
                        delta_pct=0.2337,
                        target=1.5,
                        rag="amber",
                        direction="lower_better",
                    ),
                ],
            ),
            FinancialHealthSlide(
                slide_number=3,
                title=EXACT_SLIDE_TITLES[3],
                takeaway="Spend scaled faster than Net Sales, compressing MER 13.3% MoM.",
                footnote_ids=["fn_order_date_cohort"],
                kpis=[
                    KpiValue(
                        key="net_sales",
                        label="Net Sales",
                        value=252213.63,
                        unit="currency",
                        format="$#,##0",
                        prev_value=165530.90,
                        delta_pct=0.5237,
                    ),
                    KpiValue(
                        key="total_ad_spend",
                        label="Total Ad Spend",
                        value=92400.00,
                        unit="currency",
                        format="$#,##0",
                        prev_value=52600.00,
                        delta_pct=0.7567,
                        direction="lower_better",
                    ),
                    KpiValue(
                        key="blended_mer",
                        label="Blended MER",
                        value=2.7296,
                        unit="ratio",
                        format='0.00"x"',
                        prev_value=3.1470,
                        delta_pct=-0.1326,
                        target=3.0,
                        rag="amber",
                    ),
                    KpiValue(
                        key="blended_cac",
                        label="Blended CAC",
                        value=23.66,
                        unit="currency",
                        format="$#,##0.00",
                        prev_value=21.21,
                        delta_pct=0.1155,
                        direction="lower_better",
                    ),
                    KpiValue(
                        key="blended_ncac",
                        label="Blended nCAC",
                        value=34.10,
                        unit="currency",
                        format="$#,##0.00",
                        prev_value=34.16,
                        delta_pct=-0.0018,
                        target=38.0,
                        rag="green",
                        direction="lower_better",
                    ),
                ],
                chart=ChartBlock(
                    block_id="s3_revenue_mer",
                    engine="matplotlib_300dpi",
                    chart_kind="combo_bar_line",
                    categories=months,
                    series=[
                        ChartSeries(
                            name="Net Sales",
                            kind="bar",
                            axis="primary",
                            format="$#,##0",
                            values=[
                                221400.0,
                                152100.0,
                                145300.0,
                                157800.0,
                                161200.0,
                                163400.0,
                                129600.0,
                                116300.0,
                                123100.0,
                                149900.0,
                                165530.9,
                                252213.63,
                            ],
                        ),
                        ChartSeries(
                            name="Blended MER",
                            kind="line",
                            axis="secondary",
                            format='0.00"x"',
                            values=[
                                2.84,
                                3.04,
                                3.03,
                                3.12,
                                3.16,
                                3.17,
                                2.95,
                                2.91,
                                2.93,
                                3.12,
                                3.15,
                                2.73,
                            ],
                        ),
                    ],
                    reference_line=3.0,
                    reference_label="Target MER",
                    alt_text=(
                        "Monthly Net Sales bars with Blended MER line, "
                        "December 2025 to November 2026."
                    ),
                ),
            ),
            ChannelMatrixSlide(
                slide_number=4,
                title=EXACT_SLIDE_TITLES[4],
                takeaway=(
                    "Both channels clear 1.67x break-even on platform data; "
                    "Overlap Ratio flags 1.62x over-attribution."
                ),
                footnote_ids=["fn_overlap_ratio"],
                table=TableBlock(
                    block_id="s4_matrix",
                    columns=[
                        ColumnSpec(key="channel", label="Channel", align="left"),
                        ColumnSpec(
                            key="spend",
                            label="Spend",
                            unit="currency",
                            format="$#,##0",
                            align="right",
                        ),
                        ColumnSpec(
                            key="platform_revenue",
                            label="Platform Revenue",
                            unit="currency",
                            format="$#,##0",
                            align="right",
                        ),
                        ColumnSpec(
                            key="platform_roas",
                            label="Platform ROAS",
                            unit="ratio",
                            format='0.00"x"',
                            align="right",
                        ),
                        ColumnSpec(
                            key="spend_share",
                            label="Spend Share",
                            unit="percent",
                            format="0.0%",
                            align="right",
                        ),
                        ColumnSpec(
                            key="break_even_roas",
                            label="Break-Even ROAS",
                            unit="ratio",
                            format='0.00"x"',
                            align="right",
                        ),
                    ],
                    rows=[
                        {
                            "channel": "Meta",
                            "spend": 58300.0,
                            "platform_revenue": 250690.0,
                            "platform_roas": meta_platform_roas,
                            "spend_share": 0.631,
                            "break_even_roas": 1.67,
                        },
                        {
                            "channel": "Google",
                            "spend": 34100.0,
                            "platform_revenue": 157200.0,
                            "platform_roas": 4.61,
                            "spend_share": 0.369,
                            "break_even_roas": 1.67,
                        },
                        {
                            "channel": "Total",
                            "spend": 92400.0,
                            "platform_revenue": 407890.0,
                            "platform_roas": 4.41,
                            "spend_share": 1.0,
                            "break_even_roas": 1.67,
                        },
                    ],
                    highlight_row_keys=["Total"],
                ),
                overlap_kpi=KpiValue(
                    key="overlap_ratio",
                    label="Overlap Ratio",
                    value=1.6172,
                    unit="ratio",
                    format='0.00"x"',
                    prev_value=1.3109,
                    delta_pct=0.2337,
                    target=1.5,
                    rag="amber",
                    direction="lower_better",
                ),
            ),
            MetaDeepDiveSlide(
                slide_number=5,
                title=EXACT_SLIDE_TITLES[5],
                takeaway="BFCM Serum Launch drove 31% of Meta spend at 4.62x Platform ROAS.",
                footnote_ids=["fn_meta_attribution"],
                chart=ChartBlock(
                    block_id="s5_meta_spend_roas",
                    engine="matplotlib_300dpi",
                    chart_kind="combo_bar_line",
                    categories=months,
                    series=[
                        ChartSeries(
                            name="Meta Spend",
                            kind="bar",
                            axis="primary",
                            format="$#,##0",
                            values=[
                                49100.0,
                                31500.0,
                                30200.0,
                                31800.0,
                                32100.0,
                                32400.0,
                                27700.0,
                                25200.0,
                                26500.0,
                                30200.0,
                                33400.0,
                                58300.0,
                            ],
                        ),
                        ChartSeries(
                            name="Meta Platform ROAS",
                            kind="line",
                            axis="secondary",
                            format='0.00"x"',
                            values=[
                                4.05,
                                3.71,
                                3.69,
                                3.80,
                                3.83,
                                3.85,
                                3.52,
                                3.44,
                                3.48,
                                3.79,
                                3.88,
                                4.30,
                            ],
                        ),
                    ],
                    reference_line=1.67,
                    reference_label="Break-Even ROAS",
                    alt_text="Monthly Meta spend bars with Platform ROAS line.",
                ),
                table=TableBlock(
                    block_id="s5_top_campaigns",
                    columns=[
                        ColumnSpec(key="campaign_name", label="Campaign", align="left"),
                        ColumnSpec(
                            key="spend",
                            label="Spend",
                            unit="currency",
                            format="$#,##0",
                            align="right",
                        ),
                        ColumnSpec(
                            key="platform_roas",
                            label="Platform ROAS",
                            unit="ratio",
                            format='0.00"x"',
                            align="right",
                        ),
                        ColumnSpec(
                            key="ctr",
                            label="CTR",
                            unit="percent",
                            format="0.00%",
                            align="right",
                        ),
                        ColumnSpec(
                            key="cpa",
                            label="CPA",
                            unit="currency",
                            format="$#,##0.00",
                            align="right",
                        ),
                    ],
                    rows=[
                        {
                            "campaign_name": "SB - Prospecting - Advantage+ Shopping",
                            "spend": 21400.0,
                            "platform_roas": 4.11,
                            "ctr": 0.0118,
                            "cpa": 16.70,
                        },
                        {
                            "campaign_name": "BFCM 2026 - Serum Launch",
                            "spend": 18070.0,
                            "platform_roas": 4.62,
                            "ctr": 0.0141,
                            "cpa": 14.85,
                        },
                        {
                            "campaign_name": "SB - Retargeting - 30D Engagers",
                            "spend": 9200.0,
                            "platform_roas": 5.20,
                            "ctr": 0.0185,
                            "cpa": 12.10,
                        },
                        {
                            "campaign_name": "SB - Prospecting - Broad UGC",
                            "spend": 6130.0,
                            "platform_roas": 3.55,
                            "ctr": 0.0109,
                            "cpa": 19.40,
                        },
                        {
                            "campaign_name": "SB - Retention - VIP Bundles",
                            "spend": 3500.0,
                            "platform_roas": 4.88,
                            "ctr": 0.0162,
                            "cpa": 13.30,
                        },
                    ],
                ),
            ),
            GoogleDeepDiveSlide(
                slide_number=6,
                title=EXACT_SLIDE_TITLES[6],
                takeaway="Non-Brand Search is the lowest-ROAS segment at 2.90x.",
                footnote_ids=[],
                table=TableBlock(
                    block_id="s6_segments",
                    columns=[
                        ColumnSpec(key="segment", label="Segment", align="left"),
                        ColumnSpec(
                            key="spend",
                            label="Spend",
                            unit="currency",
                            format="$#,##0",
                            align="right",
                        ),
                        ColumnSpec(
                            key="conv_value",
                            label="Conv. Value",
                            unit="currency",
                            format="$#,##0",
                            align="right",
                        ),
                        ColumnSpec(
                            key="platform_roas",
                            label="Platform ROAS",
                            unit="ratio",
                            format='0.00"x"',
                            align="right",
                        ),
                        ColumnSpec(
                            key="cpc",
                            label="CPC",
                            unit="currency",
                            format="$0.00",
                            align="right",
                        ),
                    ],
                    rows=[
                        {
                            "segment": "Brand",
                            "spend": 4200.0,
                            "conv_value": 41160.0,
                            "platform_roas": 9.80,
                            "cpc": 0.62,
                        },
                        {
                            "segment": "Non-Brand",
                            "spend": 11900.0,
                            "conv_value": 34510.0,
                            "platform_roas": 2.90,
                            "cpc": 1.84,
                        },
                        {
                            "segment": "Shopping",
                            "spend": 8600.0,
                            "conv_value": 40420.0,
                            "platform_roas": 4.70,
                            "cpc": 0.91,
                        },
                        {
                            "segment": "PMax",
                            "spend": 9400.0,
                            "conv_value": 41110.0,
                            "platform_roas": 4.37,
                            "cpc": 0.77,
                        },
                    ],
                ),
                chart=ChartBlock(
                    block_id="s6_roas_by_segment",
                    engine="native_pptx",
                    chart_kind="bar",
                    categories=["Brand", "Non-Brand", "Shopping", "PMax"],
                    series=[
                        ChartSeries(
                            name="Platform ROAS",
                            kind="bar",
                            axis="primary",
                            format='0.00"x"',
                            values=[9.80, 2.90, 4.70, 4.37],
                        )
                    ],
                    alt_text="Google Ads Platform ROAS by segment.",
                ),
            ),
            ProductRefundHealthSlide(
                slide_number=7,
                title=EXACT_SLIDE_TITLES[7],
                takeaway="SB-SERUM-01 refunds account for 70% of November refund dollars.",
                footnote_ids=["fn_order_date_cohort", "fn_sku_refund_allocation"],
                sku_table=TableBlock(
                    block_id="s7_top_skus",
                    columns=[
                        ColumnSpec(key="sku", label="SKU", align="left"),
                        ColumnSpec(
                            key="units",
                            label="Units",
                            unit="integer",
                            format="#,##0",
                            align="right",
                        ),
                        ColumnSpec(
                            key="line_item_net",
                            label="Net Line Sales",
                            unit="currency",
                            format="$#,##0",
                            align="right",
                        ),
                        ColumnSpec(
                            key="refund_rate",
                            label="Refund Rate",
                            unit="percent",
                            format="0.0%",
                            align="right",
                        ),
                    ],
                    rows=[
                        {
                            "sku": "SB-SERUM-01",
                            "units": 2010,
                            "line_item_net": 86400.0,
                            "refund_rate": 0.2234,
                        },
                        {
                            "sku": "SB-KIT-01",
                            "units": 610,
                            "line_item_net": 45200.0,
                            "refund_rate": 0.0410,
                        },
                        {
                            "sku": "SB-MOIST-01",
                            "units": 1040,
                            "line_item_net": 33600.0,
                            "refund_rate": 0.0425,
                        },
                        {
                            "sku": "SB-CLEAN-01",
                            "units": 980,
                            "line_item_net": 26460.0,
                            "refund_rate": 0.0310,
                        },
                        {
                            "sku": "SB-SPF-01",
                            "units": 720,
                            "line_item_net": 23040.0,
                            "refund_rate": 0.0380,
                        },
                        {
                            "sku": "SB-EYE-01",
                            "units": 510,
                            "line_item_net": 18360.0,
                            "refund_rate": 0.0440,
                        },
                        {
                            "sku": "SB-TONER-01",
                            "units": 490,
                            "line_item_net": 11760.0,
                            "refund_rate": 0.0290,
                        },
                        {
                            "sku": "SB-MASK-01",
                            "units": 290,
                            "line_item_net": 7393.63,
                            "refund_rate": 0.0350,
                        },
                    ],
                    highlight_row_keys=["SB-SERUM-01"],
                ),
                promo_kpis=[
                    KpiValue(
                        key="discounted_aov",
                        label="Discounted AOV",
                        value=63.20,
                        unit="currency",
                        format="$#,##0.00",
                        prev_value=61.90,
                        delta_pct=0.0210,
                    ),
                    KpiValue(
                        key="full_price_aov",
                        label="Full-Price AOV",
                        value=74.10,
                        unit="currency",
                        format="$#,##0.00",
                        prev_value=68.40,
                        delta_pct=0.0833,
                    ),
                    KpiValue(
                        key="discount_rate",
                        label="Discount Rate",
                        value=0.1304,
                        unit="percent",
                        format="0.0%",
                        prev_value=0.0610,
                        delta_pct=1.1377,
                        direction="lower_better",
                    ),
                ],
                callout=CalloutBlock(
                    block_id="s7_refund_callout",
                    severity="warn",
                    text=(
                        "SB-SERUM-01 orders placed Nov 14-22 refunded at 22.3%; "
                        "peak order-date refund rate 31.2% on Nov 18."
                    ),
                    metric_keys=["refund_rate"],
                ),
            ),
            ActionPlanDqSlide(
                slide_number=8,
                title=EXACT_SLIDE_TITLES[8],
                takeaway=(
                    "0 errors, 2 warnings; both warnings correspond to known November anomalies."
                ),
                footnote_ids=["fn_dq_persistence"],
            ),
        ],
        data_quality=DataQuality(
            scorecard=DqScorecard(
                overall_status="warn",
                counts=DqCounts.model_validate({"pass": 41, "warn": 2, "error": 0, "skipped": 0}),
                checks=[
                    DqCheck(
                        check_id="assert_line_item_reconciliation",
                        category="reconciliation",
                        status="pass",
                        observed=0.0002,
                        threshold=0.005,
                        failing_rows=0,
                    ),
                    DqCheck(
                        check_id="overlap_ratio_warn",
                        category="attribution",
                        status="warn",
                        observed=1.6172,
                        threshold=1.5,
                        failing_rows=1,
                        failures_relation="dq_failures.overlap_ratio_warn",
                    ),
                    DqCheck(
                        check_id="refund_rate_daily_warn",
                        category="anomaly",
                        status="warn",
                        observed=0.312,
                        threshold=0.25,
                        failing_rows=1,
                        failures_relation="dq_failures.refund_rate_daily_warn",
                    ),
                ],
                exclusions=DqExclusions(
                    voided_orders=33,
                    pending_orders=21,
                    null_customer_key_orders=4,
                    direct_or_organic_share=0.214,
                    unmapped_revenue_share=0.061,
                ),
            ),
            alerts=[
                AnomalyAlert(
                    alert_id="refund_rate_sku_spike",
                    severity="warn",
                    metric_key="refund_rate",
                    scope={"sku": "SB-SERUM-01"},
                    observed=0.2234,
                    baseline=0.042,
                    threshold=0.06,
                    message="SB-SERUM-01 cohort refund rate is 5.3x its baseline.",
                    slide_refs=[2, 7],
                ),
            ],
        ),
        footnotes=[
            Footnote(
                footnote_id="fn_order_date_cohort",
                slide_numbers=[3, 7],
                text=(
                    "Net Sales and Refund Rate use an order-date cohort basis: refunds are "
                    "assigned to the month in which the original order was placed, not the "
                    "month in which the refund was processed."
                ),
            ),
            Footnote(
                footnote_id="fn_sku_refund_allocation",
                slide_numbers=[7],
                text=(
                    "SKU-level refunds are allocated from order-level refunds in proportion "
                    "to each line item's net value."
                ),
            ),
            Footnote(
                footnote_id="fn_overlap_ratio",
                slide_numbers=[4],
                text=(
                    "Overlap Ratio = (Meta Platform Revenue + Google Platform Revenue) / "
                    "Shopify Net Sales = 1.62x for November 2026."
                ),
            ),
            Footnote(
                footnote_id="fn_meta_attribution",
                slide_numbers=[5],
                text=(
                    "Meta Platform ROAS uses Meta-reported purchase conversion value "
                    "(7-day click or 1-day view) and is not deduplicated."
                ),
            ),
            Footnote(
                footnote_id="fn_dq_persistence",
                slide_numbers=[8],
                text=(
                    "Data-quality checks run in dbt build: 41 passed, 2 warnings, 0 errors. "
                    "Failing rows are persisted (store_failures: true) in dq_failures."
                ),
            ),
        ],
        source_manifest_ref=SourceManifestRef(
            path="parquet/raw/_ingest_manifest.json",
            sha256="a" * 64,
            dbt_invocation_id="11111111-2222-3333-4444-555555555555",
            marts_exported_at="2026-12-01T13:58:41Z",
        ),
    )


def _extract_slide_text(slide: Any) -> str:
    chunks: list[str] = []
    for shape in slide.shapes:
        if shape.has_text_frame:
            chunks.append(shape.text_frame.text)
        if shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    chunks.append(cell.text)
    return "\n".join(chunks)


def test_render_full_8_slide_pptx_and_verify_ooxml(tmp_path: Path) -> None:
    payload = _sample_deck_payload()
    out_file = tmp_path / "demo_2026-11.pptx"

    renderer = PptxRenderer()
    result = renderer.render(payload, out_file)

    assert result.output_path == out_file
    assert result.format == "pptx"
    assert result.slide_count == 8
    assert result.font_used == "Carlito"
    assert len(result.chart_assets) == 2
    assert out_file.is_file()

    prs = Presentation(str(out_file))
    assert len(prs.slides) == 8
    assert round(prs.slide_width.inches, 3) == 13.333
    assert round(prs.slide_height.inches, 3) == 7.500

    cover = _extract_slide_text(prs.slides[0])
    assert "Inside This Review" in cover
    assert cover.count(payload.brand.client_name) == 1
    assert "Reporting Window: 2026-11-01 to 2026-11-30" in cover
    for slide_num in range(2, 9):
        text = _extract_slide_text(prs.slides[slide_num - 1])
        assert EXACT_SLIDE_TITLES[slide_num] in text

    # 2. Slides 3 & 5 embedded 300-DPI PNG pictures + alt text + speaker notes
    expected_px = {
        3: (round(12.33 * 300), round(3.25 * 300)),
        5: (round(6.80 * 300), round(4.60 * 300)),
    }
    for slide_num, (exp_w, exp_h) in expected_px.items():
        slide = prs.slides[slide_num - 1]
        pics = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
        assert len(pics) == 1, f"Slide {slide_num} should have exactly 1 embedded chart PNG"
        pic = pics[0]
        with Image.open(io.BytesIO(pic.image.blob)) as img:
            assert img.format == "PNG"
            assert abs(img.width - exp_w) <= 2
            assert abs(img.height - exp_h) <= 2
        cnv_pr = pic._element.xpath(".//*[local-name()='cNvPr']")[0]
        assert cnv_pr.get("descr")

        notes_text = slide.notes_slide.notes_text_frame.text
        assert "2026-11" in notes_text
        assert "Period" in notes_text

    # 3. Slide 6 native OOXML chart with populated c:strCache and c:numCache
    with zipfile.ZipFile(out_file, "r") as zf:
        chart_files = [
            name for name in zf.namelist() if re.fullmatch(r"ppt/charts/chart\d+\.xml", name)
        ]
        assert chart_files == ["ppt/charts/chart1.xml"]
        chart_xml = etree.fromstring(zf.read("ppt/charts/chart1.xml"))

    str_vals = chart_xml.xpath(
        ".//c:barChart/c:ser/c:cat/c:strRef/c:strCache/c:pt/c:v/text()",
        namespaces=_CHART_NS,
    )
    num_vals = chart_xml.xpath(
        ".//c:barChart/c:ser/c:val/c:numRef/c:numCache/c:pt/c:v/text()",
        namespaces=_CHART_NS,
    )
    fmt_codes = chart_xml.xpath(
        ".//c:barChart/c:ser/c:val/c:numRef/c:numCache/c:formatCode/text()",
        namespaces=_CHART_NS,
    )
    assert str_vals == ["Brand", "Non-Brand", "Shopping", "PMax"]
    assert [float(v) for v in num_vals] == pytest.approx([9.80, 2.90, 4.70, 4.37])
    assert fmt_codes == ['0.00"x"']

    # 4. Tables on Slides 4, 5, 6, 7, 8 have explicit a:lnL, a:lnR, a:lnT, a:lnB borders
    for slide_num in (4, 5, 6, 7, 8):
        slide = prs.slides[slide_num - 1]
        tables = [s.table for s in slide.shapes if s.has_table]
        assert tables, f"Slide {slide_num} expected at least one native table"
        for table in tables:
            for row in table.rows:
                for cell in row.cells:
                    tc_pr = cell._tc.find("a:tcPr", namespaces=_DRAWINGML_NS)
                    assert tc_pr is not None
                    for tag in ("a:lnL", "a:lnR", "a:lnT", "a:lnB"):
                        ln = tc_pr.find(tag, namespaces=_DRAWINGML_NS)
                        assert ln is not None, f"Missing {tag} on Slide {slide_num} table cell"
                        assert ln.get("w") is not None
                        srgb = ln.find("a:solidFill/a:srgbClr", namespaces=_DRAWINGML_NS)
                        assert srgb is not None and len(srgb.get("val", "")) == 6

    # 5. Mandatory footnotes on Slides 3, 4, 7, 8
    assert "order-date cohort basis" in _extract_slide_text(prs.slides[2])
    assert "Overlap Ratio =" in _extract_slide_text(prs.slides[3])
    s7_text = _extract_slide_text(prs.slides[6])
    assert "order-date cohort basis" in s7_text
    assert "SKU-level refunds are allocated" in s7_text
    assert "store_failures: true" in _extract_slide_text(prs.slides[7])

    # 6. Zero emails or Unicode emojis anywhere in rendered slide text or notes
    for slide_num, slide in enumerate(prs.slides, start=1):
        combined = _extract_slide_text(slide)
        if slide.has_notes_slide:
            combined += "\n" + slide.notes_slide.notes_text_frame.text
        assert not EMAIL_LIKE_RE.search(combined), f"Email found on slide {slide_num}"
        assert not _EMOJI_RE.search(combined), f"Unicode emoji found on slide {slide_num}"


def test_unsupported_schema_major_version_rejected(tmp_path: Path) -> None:
    payload = _sample_deck_payload()
    bad_payload = payload.model_copy(update={"schema_version": "2.0.0"})
    with pytest.raises(ValueError, match="Unsupported DeckPayload schema_version"):
        PptxRenderer().render(bad_payload, tmp_path / "bad.pptx")


def test_logo_assets_and_graceful_svg_fallback(tmp_path: Path) -> None:
    assets_dir = tmp_path / "assets"
    assets_dir.mkdir()
    agency_png = assets_dir / "agency.png"
    Image.new("RGBA", (400, 100), color=(31, 58, 95, 255)).save(agency_png)
    # SVG logo should gracefully fall back without crashing
    (assets_dir / "client.svg").write_text("<svg></svg>", encoding="utf-8")

    payload = _sample_deck_payload(
        agency_logo_path="agency.png",
        client_logo_path="client.svg",
    )
    out_file = tmp_path / "branded.pptx"
    PptxRenderer().render(payload, out_file, assets_dir=assets_dir)

    prs = Presentation(str(out_file))
    pics = [s for s in prs.slides[0].shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(pics) == 1
    # Aspect ratio 4:1 preserved inside max 2.0" x 0.8" -> 2.0" x 0.5"
    assert pics[0].width.inches == pytest.approx(2.0, abs=0.02)
    assert pics[0].height.inches == pytest.approx(0.5, abs=0.02)


def test_slide4_highlights_roas_below_breakeven(tmp_path: Path) -> None:
    payload = _sample_deck_payload(meta_platform_roas=1.20)
    out_file = tmp_path / "roas_alert.pptx"
    PptxRenderer().render(payload, out_file)

    prs = Presentation(str(out_file))
    s4_table = next(s.table for s in prs.slides[3].shapes if s.has_table)
    # Row 1 = Meta, Col 3 = Platform ROAS
    roas_cell = s4_table.cell(1, 3)
    run_rgb = roas_cell.text_frame.paragraphs[0].runs[0].font.color.rgb
    assert str(run_rgb) == "C62828"


def test_strict_font_enforcement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fonts_mod, "available_matplotlib_fonts", lambda: {"DejaVu Sans"})
    resolved = configure_matplotlib_fonts(["Carlito", "Liberation Sans"], strict=False)
    assert resolved == "DejaVu Sans"

    with pytest.raises(FontUnavailableError, match="Carlito"):
        configure_matplotlib_fonts(["Carlito", "Liberation Sans"], strict=True)


def test_dq_labels_use_available_dates_and_humanize_unknown_checks() -> None:
    label = PptxRenderer._dq_label
    assert label("assert_refund_rate_warn", "2026-11-18") == "Peak daily refund rate (Nov 18)"
    assert label("assert_refund_rate_warn", None) == "Peak daily refund rate"
    assert label("assert_new_check", None) == "New check"
