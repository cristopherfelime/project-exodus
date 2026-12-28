"""Canonical versioned ``DeckPayload`` (``schema_version: "1.0.0"``) Pydantic v2 models.

Matches ``docs/DATA_CONTRACTS.md`` sections 5.2-5.3 field-for-field. Renderers consume
ONLY this module plus ``exodus.payload.formatting`` (zero DuckDB/dbt/warehouse coupling).
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
EMAIL_LIKE_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

EXACT_SLIDE_TITLES: dict[int, str] = {
    1: "Title & Reporting Period",
    2: "Executive Summary",
    3: "Financial & Efficiency Health",
    4: "Paid Channel Matrix",
    5: "Meta Ads Deep Dive",
    6: "Google Ads Deep Dive",
    7: "Product, Promo & Refund Health",
    8: "Next-Month Action Plan & Data-Quality Scorecard",
}

MANDATORY_SLIDE_FOOTNOTES: dict[int, str] = {
    3: "fn_order_date_cohort",
    4: "fn_overlap_ratio",
    7: "fn_order_date_cohort",
    8: "fn_dq_persistence",
}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ReportPeriod(_StrictModel):
    month: str = Field(pattern=MONTH_RE.pattern)
    start_date: date
    end_date: date
    comparison_month: str = Field(pattern=MONTH_RE.pattern)
    comparison_type: Literal["mom"] = "mom"
    label: str = Field(min_length=3, max_length=40)


class BrandAssets(_StrictModel):
    client_name: str = Field(min_length=1, max_length=80)
    agency_name: str = Field(min_length=1, max_length=80)
    client_logo_path: str | None = None
    agency_logo_path: str | None = None
    footer_text: str = Field(min_length=1, max_length=120)
    colors: dict[str, str]
    chart_palette: list[str] = Field(min_length=2, max_length=8)
    font_stack: list[str] = Field(min_length=1, max_length=5)

    @field_validator("colors")
    @classmethod
    def _validate_colors(cls, value: dict[str, str]) -> dict[str, str]:
        required = {
            "primary",
            "secondary",
            "accent",
            "background",
            "text",
            "muted",
            "rag_green",
            "rag_amber",
            "rag_red",
        }
        missing = required - set(value.keys())
        if missing:
            raise ValueError(f"brand.colors missing required keys: {sorted(missing)}")
        for key, color in value.items():
            if not HEX_COLOR_RE.fullmatch(color):
                raise ValueError(f"brand.colors[{key!r}]={color!r} is not #RRGGBB")
        return value

    @field_validator("chart_palette")
    @classmethod
    def _validate_palette(cls, value: list[str]) -> list[str]:
        for color in value:
            if not HEX_COLOR_RE.fullmatch(color):
                raise ValueError(f"brand.chart_palette color {color!r} is not #RRGGBB")
        return value


class KpiValue(_StrictModel):
    key: str = Field(min_length=1)
    label: str = Field(min_length=1)
    value: float | None = None
    unit: Literal["currency", "ratio", "percent", "integer"]
    format: str = Field(min_length=1)
    prev_value: float | None = None
    delta_pct: float | None = None
    target: float | None = None
    rag: Literal["green", "amber", "red", "none"] = "none"
    direction: Literal["higher_better", "lower_better"] = "higher_better"


class ColumnSpec(_StrictModel):
    key: str = Field(min_length=1)
    label: str = Field(min_length=1)
    unit: Literal["currency", "ratio", "percent", "integer"] | None = None
    format: str | None = None
    align: Literal["left", "center", "right"] = "left"


class TableBlock(_StrictModel):
    block_id: str = Field(min_length=1)
    columns: list[ColumnSpec] = Field(min_length=1)
    rows: list[dict[str, str | float | int | None]]
    highlight_row_keys: list[str] = Field(default_factory=list)


class ChartSeries(_StrictModel):
    name: str = Field(min_length=1)
    kind: Literal["bar", "line"]
    axis: Literal["primary", "secondary"] = "primary"
    format: str = Field(min_length=1)
    values: list[float | None]


class ChartBlock(_StrictModel):
    block_id: str = Field(min_length=1)
    engine: Literal["native_pptx", "matplotlib_300dpi"]
    chart_kind: Literal["bar", "combo_bar_line"]
    categories: list[str] = Field(min_length=1)
    series: list[ChartSeries] = Field(min_length=1)
    reference_line: float | None = None
    reference_label: str | None = None
    alt_text: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_series_lengths(self) -> Self:
        n_cat = len(self.categories)
        for s in self.series:
            if len(s.values) != n_cat:
                raise ValueError(
                    f"ChartBlock {self.block_id!r} series {s.name!r} has {len(s.values)} "
                    f"values, expected {n_cat}"
                )
        return self


class CalloutBlock(_StrictModel):
    block_id: str = Field(min_length=1)
    severity: Literal["info", "warn", "error"]
    text: str = Field(min_length=1)
    metric_keys: list[str] = Field(default_factory=list)


class ImpactBullet(_StrictModel):
    text: str = Field(min_length=1, max_length=240)
    metric_keys: list[str] = Field(min_length=1)
    rag: Literal["green", "amber", "red", "none"] = "none"


class ActionItem(_StrictModel):
    priority: int = Field(ge=1, le=5)
    action: str = Field(min_length=1, max_length=240)
    owner: str = Field(min_length=1, max_length=80)
    metric_key: str = Field(min_length=1, max_length=60)
    target: str = Field(min_length=1, max_length=60)


class NarrativePayload(_StrictModel):
    engine: Literal["rules", "llm"]
    engine_version: str = Field(min_length=1)
    fallback_used: bool = False
    fallback_reason: str | None = None
    overall_rag: Literal["green", "amber", "red"]
    headline: str = Field(min_length=1, max_length=260)
    impact_bullets: list[ImpactBullet] = Field(min_length=3, max_length=3)
    wins: list[str] = Field(min_length=1, max_length=3)
    risks: list[str] = Field(min_length=1, max_length=3)
    slide_takeaways: dict[str, str]
    next_month_actions: list[ActionItem] = Field(min_length=3, max_length=5)


class _SlideBase(_StrictModel):
    slide_number: int = Field(ge=1, le=8)
    title: str = Field(min_length=1)
    takeaway: str | None = None
    footnote_ids: list[str] = Field(default_factory=list)


class TitleSlide(_SlideBase):
    slide_type: Literal["title"] = "title"
    client_name: str
    agency_name: str
    period_label: str
    subtitle: str = "Monthly Performance Review"


class ExecutiveSummarySlide(_SlideBase):
    slide_type: Literal["executive_summary"] = "executive_summary"
    overall_rag: Literal["green", "amber", "red"]
    kpis: list[KpiValue] = Field(min_length=4, max_length=4)
    impact_bullet_refs: list[int] = Field(default_factory=lambda: [0, 1, 2])
    wins_ref: str = "narrative.wins"
    risks_ref: str = "narrative.risks"


class FinancialHealthSlide(_SlideBase):
    slide_type: Literal["financial_health"] = "financial_health"
    kpis: list[KpiValue] = Field(min_length=5, max_length=5)
    chart: ChartBlock


class ChannelMatrixSlide(_SlideBase):
    slide_type: Literal["channel_matrix"] = "channel_matrix"
    table: TableBlock
    overlap_kpi: KpiValue
    mer_kpi_ref: str = "blended_mer"


class MetaDeepDiveSlide(_SlideBase):
    slide_type: Literal["meta_deep_dive"] = "meta_deep_dive"
    chart: ChartBlock
    table: TableBlock


class GoogleDeepDiveSlide(_SlideBase):
    slide_type: Literal["google_deep_dive"] = "google_deep_dive"
    table: TableBlock
    chart: ChartBlock


class ProductRefundHealthSlide(_SlideBase):
    slide_type: Literal["product_refund_health"] = "product_refund_health"
    sku_table: TableBlock
    promo_kpis: list[KpiValue] = Field(min_length=3, max_length=3)
    callout: CalloutBlock


class ActionPlanDqSlide(_SlideBase):
    slide_type: Literal["action_plan_dq"] = "action_plan_dq"
    action_table_ref: str = "narrative.next_month_actions"
    dq_table_ref: str = "data_quality.scorecard"


SlidePayload = Annotated[
    TitleSlide
    | ExecutiveSummarySlide
    | FinancialHealthSlide
    | ChannelMatrixSlide
    | MetaDeepDiveSlide
    | GoogleDeepDiveSlide
    | ProductRefundHealthSlide
    | ActionPlanDqSlide,
    Field(discriminator="slide_type"),
]


class DqCounts(_StrictModel):
    pass_count: int = Field(alias="pass", ge=0)
    warn: int = Field(ge=0)
    error: int = Field(ge=0)
    skipped: int = Field(ge=0)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class DqCheck(_StrictModel):
    check_id: str
    category: str
    status: Literal["pass", "warn", "fail", "error", "skipped"]
    observed: float | None = None
    threshold: float | None = None
    failing_rows: int = Field(ge=0)
    failures_relation: str | None = None


class DqExclusions(_StrictModel):
    voided_orders: int = Field(ge=0)
    pending_orders: int = Field(ge=0)
    null_customer_key_orders: int = Field(ge=0)
    direct_or_organic_share: float = Field(ge=0.0, le=1.0)
    unmapped_revenue_share: float = Field(ge=0.0, le=1.0)


class DqScorecard(_StrictModel):
    overall_status: Literal["pass", "warn", "error"]
    counts: DqCounts
    checks: list[DqCheck]
    exclusions: DqExclusions


class AnomalyAlert(_StrictModel):
    alert_id: str
    severity: Literal["info", "warn", "error"]
    metric_key: str
    scope: dict[str, str]
    observed: float
    baseline: float | None = None
    threshold: float
    message: str
    slide_refs: list[int]
    source_check_id: str | None = None


class DataQuality(_StrictModel):
    scorecard: DqScorecard
    alerts: list[AnomalyAlert]


class Footnote(_StrictModel):
    footnote_id: str = Field(min_length=1)
    slide_numbers: list[int] = Field(min_length=1)
    text: str = Field(min_length=1)


class SourceManifestRef(_StrictModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    dbt_invocation_id: str
    marts_exported_at: str


def _scan_for_emails(obj: Any, path: str = "") -> str | None:
    if isinstance(obj, str):
        if EMAIL_LIKE_RE.search(obj):
            return f"Email-like PII detected at {path or 'root'}: {obj!r}"
        return None
    if isinstance(obj, dict):
        for k, v in obj.items():
            hit = _scan_for_emails(v, f"{path}.{k}" if path else str(k))
            if hit:
                return hit
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            hit = _scan_for_emails(v, f"{path}[{i}]")
            if hit:
                return hit
    return None


class DeckPayload(_StrictModel):
    """Canonical versioned ``DeckPayload`` v1.0.0 contract consumed by all renderers."""

    schema_version: Literal["1.0.0"] = "1.0.0"
    generated_at: AwareDatetime
    client_slug: str = Field(min_length=1)
    report_period: ReportPeriod
    brand: BrandAssets
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    reporting_timezone: str
    narrative: NarrativePayload
    slides: list[SlidePayload] = Field(min_length=8, max_length=8)
    data_quality: DataQuality
    footnotes: list[Footnote]
    source_manifest_ref: SourceManifestRef

    @model_validator(mode="after")
    def _validate_invariants(self) -> Self:
        # 1. Exact 8 slides ordered 1..8 with exact contract titles
        for idx, slide in enumerate(self.slides, start=1):
            if slide.slide_number != idx:
                raise ValueError(
                    f"Slide at position {idx} has slide_number={slide.slide_number}, expected {idx}"
                )
            expected_title = EXACT_SLIDE_TITLES[idx]
            if slide.title != expected_title:
                raise ValueError(
                    f"Slide {idx} title {slide.title!r} != contract title {expected_title!r}"
                )

        # 2. Chart engine assignment per ADR-002 / DATA_CONTRACTS Sec 5.3
        slide3 = self.slides[2]
        slide5 = self.slides[4]
        slide6 = self.slides[5]
        assert isinstance(slide3, FinancialHealthSlide)
        assert isinstance(slide5, MetaDeepDiveSlide)
        assert isinstance(slide6, GoogleDeepDiveSlide)
        if slide3.chart.engine != "matplotlib_300dpi":
            raise ValueError("Slide 3 chart must use engine='matplotlib_300dpi'")
        if slide5.chart.engine != "matplotlib_300dpi":
            raise ValueError("Slide 5 chart must use engine='matplotlib_300dpi'")
        if slide6.chart.engine != "native_pptx":
            raise ValueError("Slide 6 chart must use engine='native_pptx'")

        # 3. Footnote integrity & mandatory footnotes on Slides 3, 4, 7, 8
        fn_ids = {f.footnote_id for f in self.footnotes}
        for slide in self.slides:
            for fid in slide.footnote_ids:
                if fid not in fn_ids:
                    raise ValueError(
                        f"Slide {slide.slide_number} references unknown footnote_id {fid!r}"
                    )
            mandatory = MANDATORY_SLIDE_FOOTNOTES.get(slide.slide_number)
            if mandatory and mandatory not in slide.footnote_ids:
                raise ValueError(
                    f"Slide {slide.slide_number} missing mandatory footnote {mandatory!r}"
                )

        # 4. Recursive PII guard (zero email addresses anywhere in payload)
        pii_hit = _scan_for_emails(self.model_dump(mode="json", by_alias=True))
        if pii_hit:
            raise ValueError(pii_hit)

        return self

    def to_deterministic_json(self) -> str:
        """Serialize with sorted keys, 2-space indent, and trailing LF for golden tests."""
        raw = self.model_dump(mode="json", by_alias=True)
        return json.dumps(raw, indent=2, sort_keys=True, ensure_ascii=True) + "\n"

    def write_json(self, path: Path) -> None:
        """Atomically persist deterministic JSON to ``path``."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(self.to_deterministic_json(), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def read_json(cls, path: Path) -> DeckPayload:
        """Load and validate a persisted ``DeckPayload`` JSON file."""
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)
