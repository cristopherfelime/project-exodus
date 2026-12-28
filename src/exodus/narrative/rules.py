"""Offline commentary derived exclusively from reconciled aggregates."""

from typing import ClassVar, Literal

from exodus.config import BrandConfig
from exodus.marts.snapshot import MartSnapshot
from exodus.payload.formatting import (
    format_currency,
    format_integer,
    format_mom_delta,
    format_percent,
    format_ratio,
)
from exodus.payload.models import ActionItem, AnomalyAlert, ImpactBullet, NarrativePayload

from .base import (
    compute_kpi_rag,
    compute_overall_rag,
    current_kpis,
    google_segments,
    primary_targets,
)


def detect_anomalies(snapshot: MartSnapshot, brand: BrandConfig) -> list[AnomalyAlert]:
    k = current_kpis(snapshot)
    baseline = k.get("refund_rate_cohort")
    limit = brand.targets.max_refund_rate
    alerts = []
    # Surface the largest refund exposure first, breaking ties by SKU.
    for row in sorted(
        snapshot.product_refund_health, key=lambda r: (-(r.get("allocated_refund") or 0), r["sku"])
    ):
        rate = row.get("refund_rate_cohort")
        if baseline is None or rate is None or rate <= max(limit, 2 * baseline):
            continue
        sku = row["sku"]
        alerts.append(
            AnomalyAlert(
                alert_id="refund_rate_sku_spike",
                severity="warn",
                metric_key="refund_rate_cohort",
                scope={"sku": sku},
                observed=rate,
                baseline=baseline,
                threshold=limit,
                slide_refs=[2, 7],
                message=f"{sku} cohort refunds reached {format_percent(rate)} vs "
                f"{format_percent(baseline)} storewide.",
            )
        )
    for check in snapshot.dq.checks:
        value = check.observed_value
        if check.status not in ("warn", "fail", "error") or value is None:
            continue
        if check.check_id == "assert_refund_rate_warn":
            metric = "refund_rate_cohort"
            alert_id = "refund_rate_daily_spike"
            threshold = check.threshold_value or 0.25
            message = f"Daily cohort refunds peaked at {format_percent(value)}."
            refs = [7, 8]
        elif check.check_id == "assert_overlap_ratio_warn":
            metric = "overlap_ratio"
            threshold = check.threshold_value or brand.targets.max_overlap_ratio
            if value <= threshold:
                continue
            alert_id = "overlap_ratio_high"
            message = f"Platforms claimed {format_ratio(value)} Shopify Net Sales."
            refs = [4, 8]
        else:
            continue
        alerts.append(
            AnomalyAlert(
                alert_id=alert_id,
                severity="warn" if check.status == "warn" else "error",
                metric_key=metric,
                scope={"month": snapshot.report_month},
                observed=value,
                baseline=k.get("prev_" + metric),
                threshold=threshold,
                message=message,
                slide_refs=refs,
                source_check_id=check.check_id,
            )
        )
    return alerts


class DeterministicRuleEngine:
    name: ClassVar[Literal["rules", "llm"]] = "rules"
    ENGINE_VERSION = "rules-1.0.0"

    def compose(self, snapshot: MartSnapshot, brand: BrandConfig) -> NarrativePayload:
        k = current_kpis(snapshot)
        t = brand.targets
        rags = {
            key: compute_kpi_rag(k.get(key), target, direction, t.rag_tolerance_pct)
            for key, (target, direction) in primary_targets(brand).items()
        }
        mer = format_ratio(k.get("blended_mer"))
        goal = format_ratio(t.target_mer)
        overlap = format_ratio(k.get("overlap_ratio"))
        refund = format_percent(k.get("refund_rate_cohort"))
        ncac = format_currency(k.get("blended_ncac"), currency=brand.currency, decimals=2)
        sales = format_currency(k.get("net_sales"), currency=brand.currency)
        growth = k.get("mom_net_sales_delta_pct")
        change = format_mom_delta(growth)
        if growth is None:
            trend = f"were {sales}"
        elif abs(growth) < 0.0005:
            trend = "held flat MoM"
        else:
            verb = "grew" if growth > 0 else "declined"
            trend = f"{verb} {change}"
        orders = format_integer(k.get("valid_orders"))
        order_change = format_mom_delta(k.get("mom_valid_orders_delta_pct"))
        meta = next(
            (
                r
                for r in snapshot.channel_matrix
                if r["report_month"] == snapshot.report_month and r["channel"] == "meta"
            ),
            {},
        )
        weakest = min(
            (r for r in google_segments(snapshot) if r["platform_roas"] is not None),
            key=lambda r: r["platform_roas"],
            default=None,
        )
        alerts = detect_anomalies(snapshot, brand)
        spike = next((a for a in alerts if "sku" in a.scope), None)
        actions = []

        def add(action: str, owner: str, key: str, target: str) -> None:
            actions.append(
                ActionItem(
                    priority=len(actions) + 1,
                    action=action,
                    owner=owner,
                    metric_key=key,
                    target=target,
                )
            )

        risk_key = max(
            ("blended_mer", "blended_ncac", "refund_rate_cohort"),
            key=lambda key: ("none", "green", "amber", "red").index(rags[key]),
        )
        ncac_goal = format_currency(t.target_ncac, currency=brand.currency, decimals=2)
        cap = format_percent(t.max_refund_rate)
        focus = {
            "blended_mer": f"Blended MER {mer} vs {goal} target",
            "blended_ncac": f"Blended nCAC {ncac} vs {ncac_goal} target",
            "refund_rate_cohort": f"Cohort refunds {refund} vs {cap} limit",
        }[risk_key] + "."
        if spike:
            risk_key = "refund_rate_cohort"
            focus = spike.message
            add(
                f"Audit {spike.scope['sku']} return reasons and product claims.",
                "Operations",
                risk_key,
                "<= " + cap,
            )
        if rags["overlap_ratio"] in ("amber", "red"):
            add(
                "Run a Meta retargeting holdout to measure incremental sales.",
                "Paid Social",
                "overlap_ratio",
                "<= " + format_ratio(t.max_overlap_ratio),
            )
        if weakest:
            segment = weakest["segment"]
            google = (
                f"{segment} had the lowest Google ROAS at {format_ratio(weakest['platform_roas'])}."
            )
            add(
                f"Test tighter bids on Google {segment} before scaling.",
                "Paid Search",
                "platform_roas",
                ">= " + format_ratio(brand.break_even_roas),
            )
        else:
            google = "No Google segment had measurable return on spend."
        add(
            "Review weekly spend against Shopify Net Sales before scaling.",
            "Growth",
            "blended_mer",
            ">= " + goal,
        )
        if len(actions) < 3 or rags["blended_ncac"] in ("amber", "red"):
            add(
                "Test acquisition creative against the current control.",
                "Paid Social",
                "blended_ncac",
                "<= " + ncac_goal,
            )
        if len(actions) < 3:
            add(
                "Review cohort refunds by product.",
                "Operations",
                "refund_rate_cohort",
                "<= " + cap,
            )
        wins = []
        if growth is not None and growth > 0:
            wins.append(f"Net Sales {change}")
        if rags["blended_ncac"] == "green":
            wins.append(f"nCAC on target at {ncac}")
        if rags["blended_mer"] == "green":
            wins.append(f"MER on target at {mer}")
        risks = []
        if spike:
            risks.append(f"{spike.scope['sku']} refunds {format_percent(spike.observed)}")
        for key, label in (
            ("blended_mer", f"MER below target at {mer}"),
            ("blended_ncac", f"nCAC above target at {ncac}"),
            ("refund_rate_cohort", f"Cohort refunds {refund}"),
            ("overlap_ratio", f"Overlap at {overlap}"),
        ):
            if rags[key] in ("amber", "red"):
                risks.append(label)
        driver = (
            f"{spike.scope['sku']} refunds reached {format_percent(spike.observed)}"
            if spike
            else f"{orders} valid orders"
        )
        caveat = f"Overlap Ratio {overlap} can double count. Use Blended MER {mer} for budgets."
        spend = format_currency(k.get("total_ad_spend"), currency=brand.currency)
        meta_roas = format_ratio(meta.get("platform_roas"))
        floor = format_ratio(brand.break_even_roas)
        dq = snapshot.dq
        return NarrativePayload(
            engine="rules",
            engine_version=self.ENGINE_VERSION,
            overall_rag=compute_overall_rag(rags.values()),
            headline=f"Net Sales {change} with Blended MER at {mer} vs {goal} target. {driver}.",
            impact_bullets=[
                ImpactBullet(
                    text=f"Net Sales {sales} ({change}) on {orders} valid orders ({order_change}).",
                    metric_keys=["net_sales", "valid_orders"],
                    rag="none" if growth is None else "green" if growth >= 0 else "amber",
                ),
                ImpactBullet(text=focus, metric_keys=[risk_key], rag=rags[risk_key]),
                ImpactBullet(
                    text=caveat,
                    metric_keys=["overlap_ratio", "blended_mer"],
                    rag=rags["overlap_ratio"],
                ),
            ],
            wins=wins or [f"{orders} valid orders"],
            risks=risks[:3] or ["Watch for duplicate ad credit"],
            slide_takeaways={
                "3": f"Net Sales {trend} on {spend} in ad spend.",
                "4": f"At {overlap} overlap, use MER of {mer} to set budgets.",
                "5": f"Meta reported {meta_roas} ROAS against {floor} break-even.",
                "6": google,
                "7": spike.message if spike else f"Order-date cohort refunds were {refund}.",
                "8": f"{dq.pass_count} passed, {dq.warn_count} warnings, {dq.error_count} errors.",
            },
            next_month_actions=actions,
        )
