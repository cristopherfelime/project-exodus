"""Build a portable v1 deck from a single month-scoped mart snapshot."""

import calendar
import os
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from exodus.config import BrandConfig, ClientWorkspace, resolve_clients_root
from exodus.marts.snapshot import MartSnapshot
from exodus.narrative.base import (
    Row,
    compute_kpi_rag,
    current_kpis,
    google_segments,
    primary_targets,
    top_meta,
    top_skus,
)
from exodus.narrative.rules import detect_anomalies

from . import models as m
from .formatting import format_ratio

_COHORT = (
    "Net Sales and Refund Rate use an order-date cohort basis: refunds are assigned to the month "
    "in which the original order was placed, not the month in which the refund was processed. "
    "Net Sales equals Subtotal minus Refunded Amount and excludes shipping and taxes. Figures "
    "will differ from Shopify Analytics, which records refunds on the refund-processed date, "
    "and prior months may restate as late refunds arrive."
)
_MONEY = "$#,##0"
_COST = "$#,##0.00"
_RATIO = '0.00"x"'
_PCT = "0.0%"
_LABELS = {
    "blended_mer": ("Blended MER", _RATIO),
    "blended_ncac": ("Blended nCAC", _COST),
    "refund_rate_cohort": ("Refund Rate (Cohort)", _PCT),
    "overlap_ratio": ("Overlap Ratio", _RATIO),
    "net_sales": ("Net Sales", _MONEY),
    "total_ad_spend": ("Total Ad Spend", _MONEY),
    "blended_cac": ("Blended CAC", _COST),
    "discounted_aov": ("Discounted AOV", _COST),
    "full_price_aov": ("Full-Price AOV", _COST),
    "discount_rate": ("Discount Rate", _PCT),
    "channel": ("Channel", None),
    "spend": ("Spend", _MONEY),
    "platform_revenue": ("Platform Revenue", _MONEY),
    "platform_roas": ("Platform ROAS", _RATIO),
    "spend_share": ("Spend Share", _PCT),
    "break_even_roas": ("Break-Even ROAS", _RATIO),
    "campaign_name": ("Campaign", None),
    "ctr": ("CTR", "0.00%"),
    "cpa": ("CPA", _COST),
    "segment": ("Segment", None),
    "conv_value": ("Conv. Value", _MONEY),
    "cpc": ("CPC", "$0.00"),
    "sku": ("SKU", None),
    "units": ("Units", "#,##0"),
    "line_item_net": ("Net Line Sales", _MONEY),
    "refund_rate": ("Refund Rate", _PCT),
}
_UNITS = {
    _RATIO: "ratio",
    _MONEY: "currency",
    _COST: "currency",
    "$0.00": "currency",
    _PCT: "percent",
    "0.00%": "percent",
    "#,##0": "integer",
    None: None,
}


def _table(
    block: str, keys: list[str], rows: list[Row], highlight: list[str] | None = None
) -> m.TableBlock:
    columns = []
    for key in keys:
        label, fmt = _LABELS[key]
        columns.append(
            m.ColumnSpec(
                key=key, label=label, unit=_UNITS[fmt], format=fmt, align="right" if fmt else "left"
            )
        )
    return m.TableBlock(
        block_id=block,
        columns=columns,
        rows=[{key: r.get(key) for key in keys} for r in rows],
        highlight_row_keys=highlight or [],
    )


def _matrix(snapshot: MartSnapshot, brand: BrandConfig) -> m.TableBlock:
    by_channel = {
        r["channel"]: r
        for r in snapshot.channel_matrix
        if r["report_month"] == snapshot.report_month
    }
    rows = [
        {
            **by_channel.get(key, {}),
            "channel": key.title(),
            "break_even_roas": brand.break_even_roas,
        }
        for key in ("meta", "google")
    ]
    spend = sum(r.get("spend") or 0 for r in rows)
    revenue = sum(r.get("platform_revenue") or 0 for r in rows)
    rows.append(
        dict(
            channel="Total",
            spend=spend,
            platform_revenue=revenue,
            platform_roas=revenue / spend if spend else None,
            spend_share=1 if spend else None,
            break_even_roas=brand.break_even_roas,
        )
    )
    return _table(
        "s4_matrix",
        ["channel", "spend", "platform_revenue", "platform_roas", "spend_share", "break_even_roas"],
        rows,
        ["Total"],
    )


def _combo(
    months: list[str],
    rows: list[Row],
    block: str,
    bar: tuple[str, str],
    line: tuple[str, str],
    reference: float,
    label: str,
) -> m.ChartBlock:
    history = {r["report_month"]: r for r in rows}

    def values(key: str):
        return [history.get(month, {}).get(key) for month in months]

    return m.ChartBlock(
        block_id=block,
        engine="matplotlib_300dpi",
        chart_kind="combo_bar_line",
        categories=months,
        series=[
            m.ChartSeries(name=bar[0], kind="bar", format=_MONEY, values=values(bar[1])),
            m.ChartSeries(
                name=line[0], kind="line", axis="secondary", format=_RATIO, values=values(line[1])
            ),
        ],
        reference_line=reference,
        reference_label=label,
        alt_text=f"Monthly {bar[0]} bars with {line[0]} line from {months[0]} to {months[-1]}.",
    )


def _quality(snapshot: MartSnapshot, brand: BrandConfig) -> m.DataQuality:
    dq = snapshot.dq
    checks = []
    unmapped = 0.0
    for c in dq.checks:
        if c.check_id == "assert_unmapped_revenue_share":
            unmapped = c.observed_value or 0
        checks.append(
            m.DqCheck(
                check_id=c.check_id,
                category=c.category,
                status=c.status,
                observed=c.observed_value,
                threshold=c.threshold_value,
                failing_rows=c.failing_rows,
                failures_relation=c.failures_relation,
            )
        )
    return m.DataQuality(
        scorecard=m.DqScorecard(
            overall_status=dq.overall_status,
            counts=m.DqCounts(
                pass_count=dq.pass_count,
                warn=dq.warn_count,
                error=dq.error_count,
                skipped=dq.skipped_count,
            ),
            checks=checks,
            exclusions=m.DqExclusions(
                **dq.exclusions.model_dump(exclude={"meta_sentinel_cells"}),
                unmapped_revenue_share=unmapped,
            ),
        ),
        alerts=detect_anomalies(snapshot, brand),
    )


def _footnotes(snapshot: MartSnapshot, brand: BrandConfig, k: Row, label: str) -> list[m.Footnote]:
    dq = snapshot.dq
    setting = brand.attribution.meta_attribution_setting
    overlap = k.get("overlap_ratio")
    status = (
        "unavailable"
        if overlap is None
        else ("material over-attribution" if overlap > 1.5 else "within expected range")
    )
    notes = [
        ("fn_order_date_cohort", [3, 7], _COHORT),
        (
            "fn_sku_refund_allocation",
            [7],
            "SKU-level refunds are allocated from order-level refunds in proportion to each "
            "line item's net value.",
        ),
        (
            "fn_overlap_ratio",
            [4],
            "Overlap Ratio = (Meta Platform Revenue + Google Platform Revenue) / Shopify Net Sales "
            f"= {format_ratio(overlap)} for {label} ({status}). Meta uses {setting} and Google "
            "reports its own conversion value, so both can claim the same orders. "
            f"Use Blended MER ({format_ratio(k.get('blended_mer'))}) for budget decisions.",
        ),
        (
            "fn_meta_attribution",
            [5],
            f"Meta Platform ROAS uses Meta-reported purchase conversion value ({setting}) "
            "and is not deduplicated against Google or organic orders.",
        ),
        (
            "fn_google_attribution",
            [6],
            "Google Platform ROAS uses Google Ads reported conversion value "
            "and is not deduplicated against Meta or organic orders.",
        ),
        (
            "fn_dq_persistence",
            [8],
            f"dbt build checks: {dq.pass_count} passed, {dq.warn_count} warnings, "
            f"{dq.error_count} errors. Failing rows are persisted (store_failures: true) in the "
            f"dq_failures schema of {snapshot.client_slug}.duckdb for audit. "
            "Warnings do not block the report. Errors block rendering.",
        ),
    ]
    return [
        m.Footnote(footnote_id=key, slide_numbers=slides, text=text) for key, slides, text in notes
    ]


def _assets(brand: BrandConfig, env: Mapping[str, str]) -> m.BrandAssets:
    def logo(path: str | None) -> str | None:
        if not path:
            return None
        workspace = ClientWorkspace(brand.client_slug, resolve_clients_root(env=env))
        return str(workspace.path(path.replace("\\", "/")))

    return m.BrandAssets(
        client_name=brand.client.display_name,
        agency_name=brand.agency.display_name,
        client_logo_path=logo(brand.client.logo_path),
        agency_logo_path=logo(brand.agency.logo_path),
        footer_text=brand.agency.footer_text or brand.agency.display_name,
        **brand.theme.model_dump(),
    )


def _rounded(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    if isinstance(value, dict):
        return {key: _rounded(v) for key, v in value.items()}
    return value


def build_deck_payload(
    snapshot: MartSnapshot,
    narrative: m.NarrativePayload,
    brand: BrandConfig,
    *,
    env: Mapping[str, str] | None = None,
) -> m.DeckPayload:
    if snapshot.client_slug != brand.client_slug:
        raise ValueError("Snapshot and brand must belong to the same client")
    env = os.environ if env is None else env
    tz = ZoneInfo(brand.reporting_timezone)
    epoch = env.get("SOURCE_DATE_EPOCH")
    generated = datetime.now(tz) if epoch is None else datetime.fromtimestamp(int(epoch), tz)
    start = date.fromisoformat(snapshot.report_month + "-01")
    period = m.ReportPeriod(
        month=snapshot.report_month,
        start_date=start,
        end_date=start.replace(day=calendar.monthrange(start.year, start.month)[1]),
        comparison_month=snapshot.prior_month,
        label=start.strftime("%B %Y"),
    )
    # Pad missing months with nulls, never include future observations.
    end = start.year * 12 + start.month - 1
    months = [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(end - 11, end + 1)]
    assets = _assets(brand, env)
    k = current_kpis(snapshot)
    quality = _quality(snapshot, brand)
    notes = _footnotes(snapshot, brand, k, period.label)
    targets = primary_targets(brand)

    def kpi(key: str) -> m.KpiValue:
        label, fmt = _LABELS[key]
        lower = key in ("blended_cac", "total_ad_spend", "discount_rate")
        target, direction = targets.get(key, (None, "lower_better" if lower else "higher_better"))
        return m.KpiValue(
            key=key,
            label=label,
            unit=_UNITS[fmt],
            format=fmt,
            value=k.get(key),
            prev_value=k.get("prev_" + key),
            delta_pct=k.get(f"mom_{key}_delta_pct"),
            target=target,
            direction=direction,
            rag=compute_kpi_rag(k.get(key), target, direction, brand.targets.rag_tolerance_pct),
        )

    def slide(number: int) -> Row:
        return dict(
            slide_number=number,
            title=m.EXACT_SLIDE_TITLES[number],
            takeaway=narrative.headline
            if number == 2
            else narrative.slide_takeaways.get(str(number)),
            footnote_ids=[n.footnote_id for n in notes if number in n.slide_numbers],
        )

    segments = google_segments(snapshot)
    segment_names = [row["segment"] for row in segments]
    spend = sum(row["spend"] for row in segments)
    revenue = sum(row["conv_value"] for row in segments)
    clicks = sum(
        row["clicks"] for row in snapshot.google_campaigns if row["segment"] in segment_names
    )
    google_total = dict(
        segment="Total",
        spend=spend,
        conv_value=revenue,
        platform_roas=revenue / spend if spend else None,
        cpc=spend / clicks if clicks else None,
    )
    products = [
        {**r, "units": r["units_sold"], "refund_rate": r.get("refund_rate_cohort")}
        for r in top_skus(snapshot)
    ]
    hot = [r["sku"] for r in products if (r["refund_rate"] or 0) > brand.targets.max_refund_rate]
    alert = next((a for a in quality.alerts if a.metric_key == "refund_rate_cohort"), None)
    slides = [
        m.TitleSlide(
            **slide(1),
            client_name=assets.client_name,
            agency_name=assets.agency_name,
            period_label=period.label,
        ),
        m.ExecutiveSummarySlide(
            **slide(2), overall_rag=narrative.overall_rag, kpis=[kpi(key) for key in targets]
        ),
        m.FinancialHealthSlide(
            **slide(3),
            kpis=[
                kpi(key)
                for key in (
                    "net_sales",
                    "total_ad_spend",
                    "blended_mer",
                    "blended_cac",
                    "blended_ncac",
                )
            ],
            chart=_combo(
                months,
                snapshot.monthly_kpis,
                "s3_revenue_mer",
                ("Net Sales", "net_sales"),
                ("Blended MER", "blended_mer"),
                brand.targets.target_mer,
                "Target MER",
            ),
        ),
        m.ChannelMatrixSlide(
            **slide(4), table=_matrix(snapshot, brand), overlap_kpi=kpi("overlap_ratio")
        ),
        m.MetaDeepDiveSlide(
            **slide(5),
            chart=_combo(
                months,
                [r for r in snapshot.channel_matrix if r["channel"] == "meta"],
                "s5_meta_spend_roas",
                ("Meta Spend", "spend"),
                ("Meta Platform ROAS", "platform_roas"),
                brand.break_even_roas,
                "Break-Even ROAS",
            ),
            table=_table(
                "s5_top_campaigns",
                ["campaign_name", "spend", "platform_roas", "ctr", "cpa"],
                top_meta(snapshot),
            ),
        ),
        m.GoogleDeepDiveSlide(
            **slide(6),
            table=_table(
                "s6_segments",
                ["segment", "spend", "conv_value", "platform_roas", "cpc"],
                [*segments, google_total],
                ["Total"],
            ),
            chart=m.ChartBlock(
                block_id="s6_roas_by_segment",
                engine="native_pptx",
                chart_kind="bar",
                categories=segment_names,
                series=[
                    m.ChartSeries(
                        name="Platform ROAS",
                        kind="bar",
                        format=_RATIO,
                        values=[r["platform_roas"] for r in segments],
                    )
                ],
                alt_text="Google Ads Platform ROAS by segment.",
            ),
        ),
        m.ProductRefundHealthSlide(
            **slide(7),
            sku_table=_table(
                "s7_top_skus", ["sku", "units", "line_item_net", "refund_rate"], products, hot
            ),
            promo_kpis=[kpi(key) for key in ("discounted_aov", "full_price_aov", "discount_rate")],
            callout=m.CalloutBlock(
                block_id="s7_refund_callout",
                severity=alert.severity if alert else "info",
                text=alert.message if alert else "No cohort refund spike detected.",
                metric_keys=["refund_rate_cohort"],
            ),
        ),
        m.ActionPlanDqSlide(**slide(8)),
    ]
    p = snapshot.provenance
    deck = m.DeckPayload(
        generated_at=generated,
        client_slug=snapshot.client_slug,
        report_period=period,
        brand=assets,
        currency=brand.currency,
        reporting_timezone=brand.reporting_timezone,
        narrative=narrative,
        slides=slides,
        data_quality=quality,
        footnotes=notes,
        source_manifest_ref=m.SourceManifestRef(
            path=p.manifest_path,
            sha256=p.manifest_sha256,
            dbt_invocation_id=p.dbt_invocation_id,
            marts_exported_at=p.marts_exported_at,
        ),
    )
    return m.DeckPayload.model_validate(_rounded(deck.model_dump(by_alias=True)))
