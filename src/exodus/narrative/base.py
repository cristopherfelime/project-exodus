"""Shared report calculations used by the narrative and slide builder."""

from collections.abc import Iterable
from typing import Any, ClassVar, Literal, Protocol

from exodus.config import BrandConfig
from exodus.marts.snapshot import MartSnapshot
from exodus.payload.models import NarrativePayload

type Row = dict[str, Any]
type Direction = Literal["higher_better", "lower_better"]
type Rag = Literal["green", "amber", "red"]


class NarrativeEngine(Protocol):
    name: ClassVar[Literal["rules", "llm"]]

    def compose(self, snapshot: MartSnapshot, brand: BrandConfig) -> NarrativePayload: ...


def compute_kpi_rag(
    value: float | None, target: float | None, direction: Direction, tolerance_pct: float
) -> Rag | Literal["none"]:
    if value is None or target is None:
        return "none"
    if direction == "higher_better":
        if value >= target:
            return "green"
        return "amber" if value >= target * (1 - tolerance_pct) else "red"
    if value <= target:
        return "green"
    return "amber" if value <= target * (1 + tolerance_pct) else "red"


def compute_overall_rag(primary_rags: Iterable[str]) -> Rag:
    statuses = list(primary_rags)
    if statuses.count("red") >= 2:
        return "red"
    return "amber" if "amber" in statuses or "red" in statuses else "green"


def primary_targets(brand: BrandConfig) -> dict[str, tuple[float, Direction]]:
    t = brand.targets
    return {
        "blended_mer": (t.target_mer, "higher_better"),
        "blended_ncac": (t.target_ncac, "lower_better"),
        "refund_rate_cohort": (t.max_refund_rate, "lower_better"),
        "overlap_ratio": (t.max_overlap_ratio, "lower_better"),
    }


def current_kpis(snapshot: MartSnapshot) -> Row:
    months = {r["report_month"]: r for r in snapshot.monthly_kpis}
    current = months[snapshot.report_month].copy()
    for key, value in months.get(snapshot.prior_month, {}).items():
        if key.startswith(("prev_", "mom_")) or not isinstance(value, (int, float)):
            continue
        current.setdefault(f"prev_{key}", value)
    for key, value in list(current.items()):
        if key.startswith("prev_"):
            metric = key[5:]
            now = current.get(metric)
            if value and now is not None:
                current.setdefault(f"mom_{metric}_delta_pct", (now - value) / value)
    return current


def google_segments(snapshot: MartSnapshot) -> list[Row]:
    result = []
    for segment in ("Brand", "Non-Brand", "Shopping", "PMax"):
        rows = [r for r in snapshot.google_campaigns if r["segment"] == segment]
        spend = sum(r["spend"] for r in rows)
        revenue = sum(r["platform_revenue"] for r in rows)
        clicks = sum(r["clicks"] for r in rows)
        result.append(
            dict(
                segment=segment,
                spend=spend,
                conv_value=revenue,
                platform_roas=revenue / spend if spend else None,
                cpc=spend / clicks if clicks else None,
            )
        )
    return result


def top_meta(snapshot: MartSnapshot) -> list[Row]:
    mapped = [
        r
        for r in snapshot.meta_campaigns
        if "unmapped" not in (r.get("campaign_id"), r.get("platform_campaign_id"))
    ]
    return sorted(mapped, key=lambda r: (-r["spend"], r.get("campaign_id", "")))[:5]


def top_skus(snapshot: MartSnapshot) -> list[Row]:
    return sorted(snapshot.product_refund_health, key=lambda r: (-r["line_item_net"], r["sku"]))[:8]
