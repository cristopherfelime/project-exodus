"""Optional aggregate-only BYOK editing with local numeric verification."""

import json
import logging
import math
import os
import re
from collections.abc import Mapping
from typing import ClassVar, Literal, Protocol

import httpx

from exodus.config import BrandConfig
from exodus.marts.snapshot import MartSnapshot
from exodus.payload.formatting import currency_symbol
from exodus.payload.models import EMAIL_LIKE_RE, NarrativePayload

from .base import Row, current_kpis, google_segments, top_meta, top_skus
from .rules import DeterministicRuleEngine, detect_anomalies

logger = logging.getLogger(__name__)


class LlmClient(Protocol):
    def complete(self, prompt: str) -> str: ...


class HttpxOpenAiCompatibleClient:
    def __init__(self, brand: BrandConfig, *, env: Mapping[str, str] | None = None):
        self.config = brand.narrative.llm
        self.env = os.environ if env is None else env

    def complete(self, prompt: str) -> str:
        key = self.env.get(self.config.api_key_env or "EXODUS_LLM_API_KEY")
        if not key or not key.strip():
            raise _MissingKey
        provider = self.env.get("EXODUS_LLM_PROVIDER", "openai")
        model = self.env.get("EXODUS_LLM_MODEL")
        base = self.env.get("EXODUS_LLM_BASE_URL")
        if not model or (provider.lower() != "openai" and not base):
            raise ValueError("Missing provider configuration")
        url = (base or "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
        transport = httpx.HTTPTransport(retries=self.config.max_retries)
        with httpx.Client(transport=transport, timeout=self.config.timeout_s) as client:
            response = client.post(
                url,
                headers={"Authorization": f"Bearer {key}"},
                json={
                    "model": model,
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                },
            )
            response.raise_for_status()
            return response.json()["choices"][0]["message"]["content"]


class _MissingKey(Exception):
    pass


# Only known numeric fields can enter the prompt. No campaign names, identifiers or
# arbitrary mart columns are serialized.
_FIELDS = {
    "currency": set(
        [
            "net_sales",
            "gross_sales",
            "subtotal",
            "refunded_amount",
            "discount_amount",
            "total_ad_spend",
            "meta_spend",
            "google_spend",
            "meta_platform_revenue",
            "google_platform_revenue",
            "aov",
            "net_aov",
            "discounted_aov",
            "full_price_aov",
            "blended_ncac",
            "blended_cac",
            "spend",
            "platform_revenue",
            "cpc",
            "cpa",
            "conv_value",
            "line_item_gross",
            "allocated_discount",
            "line_item_net",
            "allocated_refund",
            "target_ncac",
            "target_aov",
        ]
    ),
    "percent": set(
        [
            "refund_rate_cohort",
            "refunded_order_rate",
            "discount_rate",
            "spend_share",
            "ctr",
            "revenue_share",
            "refund_dollar_share",
            "gross_margin_pct",
            "max_refund_rate",
            "rag_tolerance_pct",
        ]
    ),
    "ratio": set(
        [
            "blended_mer",
            "overlap_ratio",
            "platform_roas",
            "target_mer",
            "max_overlap_ratio",
            "break_even_roas",
        ]
    ),
    "count": set(
        [
            "valid_orders",
            "new_customers",
            "unique_customers",
            "impressions",
            "clicks",
            "conversions",
            "units_sold",
            "discounted_orders",
            "full_price_orders",
            "passes",
            "warnings",
            "errors",
            "skipped",
        ]
    ),
}
_UNITS = {key: unit for unit, fields in _FIELDS.items() for key in fields}
for _key in tuple(_UNITS):
    _UNITS["prev_" + _key] = _UNITS[_key]
    _UNITS[f"mom_{_key}_delta_pct"] = "percent"


def _metrics(row: Row) -> Row:
    return {
        key: v
        for key, v in row.items()
        if key in _UNITS and type(v) in (float, int) and math.isfinite(v)
    }


def _aggregates(snapshot: MartSnapshot, brand: BrandConfig) -> dict[str, list[Row]]:
    dq = snapshot.dq
    return {
        "monthly": [_metrics(current_kpis(snapshot))],
        "targets": [_metrics(brand.targets.model_dump())],
        "channels": [
            _metrics(row)
            for row in snapshot.channel_matrix
            if row["report_month"] == snapshot.report_month
        ],
        "meta": [_metrics(row) for row in top_meta(snapshot)],
        "google": [_metrics(row) for row in snapshot.google_campaigns],
        "segments": [_metrics(row) for row in google_segments(snapshot)],
        "products": [_metrics(row) for row in top_skus(snapshot)],
        "quality": [
            dict(
                passes=dq.pass_count,
                warnings=dq.warn_count,
                errors=dq.error_count,
                skipped=dq.skipped_count,
            )
        ],
    }


_CONTEXT = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+"
    r"(?:[12]?\d|3[01])(?:\s*[-–]\s*\d{1,2})?\b(?![%x]|\.\d)"
    r"|\b(?:slide|day)s?\s*#?\d+(?:\s*[-–]\s*\d+)?\b|\b\d+[- ]days?\b"
    r"|(?<![$\d,.+-])\b(?:19|20)\d{2}(?:-\d{2}(?:-\d{2})?)?\b(?![%x]|\.\d)"
    r"|\b[a-z][a-z0-9]*(?:-[a-z0-9]+)+-\d+\b",
    re.I,
)


def _claims(text: str, brand: BrandConfig):
    prefix = re.escape(currency_symbol(brand.currency).strip())
    pattern = re.compile(
        rf"(?P<sign>[+-]?)(?P<currency>{prefix}|\$|USD\b)?\s*"
        r"(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)"
        r"(?P<suffix>\s*(?:%|[xkm]\b))?",
        re.I,
    )
    for match in pattern.finditer(_CONTEXT.sub(" ", text)):
        value = float(match["sign"] + match["number"].replace(",", ""))
        suffix = (match["suffix"] or "").strip().lower()
        if match["currency"]:
            yield "currency", value * {"k": 1000, "m": 1000000}.get(suffix, 1), match[0].strip()
        elif suffix == "%":
            yield "percent", value / 100, match[0].strip()
        elif suffix == "x":
            yield "ratio", value, match[0].strip()
        else:
            yield "count", value, match[0].strip()


def _prose(payload: NarrativePayload) -> list[str]:
    return [
        payload.headline,
        *(b.text for b in payload.impact_bullets),
        *payload.wins,
        *payload.risks,
        *payload.slide_takeaways.values(),
        *(a.action for a in payload.next_month_actions),
        *(a.target for a in payload.next_month_actions),
    ]


def verify_numeric_fidelity(
    payload: NarrativePayload, snapshot: MartSnapshot, brand: BrandConfig
) -> list[str]:
    allowed = {unit: set() for unit in _FIELDS}
    for rows in _aggregates(snapshot, brand).values():
        for row in rows:
            for key, value in row.items():
                allowed[_UNITS[key]].add(value)
    for alert in detect_anomalies(snapshot, brand):
        allowed["ratio" if alert.metric_key == "overlap_ratio" else "percent"].add(alert.observed)
    # The exact display strings supplied in the draft are legitimate even when
    # presentation rounding alone exceeds 0.1%. Never widen the tolerance around them.
    draft = DeterministicRuleEngine().compose(snapshot, brand)
    displayed = {
        (unit, token)
        for line in _prose(draft)
        for unit, _, token in _claims(line, brand)
        if unit in ("percent", "ratio")
    }
    errors = []
    for text in _prose(payload):
        for unit, value, token in _claims(text, brand):
            if (unit, token) in displayed:
                continue
            if not any(
                abs(value - ref) <= (1 if unit == "currency" else abs(ref) * 0.001) + 1e-12
                for ref in allowed[unit]
            ):
                errors.append(token)
    return errors


class ByokLlmNarrativeAdapter:
    name: ClassVar[Literal["rules", "llm"]] = "llm"
    ENGINE_VERSION = "llm-1.0.0"

    def __init__(self, client: LlmClient | None = None, *, env: Mapping[str, str] | None = None):
        self.client = client
        self.env = env

    def compose(self, snapshot: MartSnapshot, brand: BrandConfig) -> NarrativePayload:
        draft = DeterministicRuleEngine().compose(snapshot, brand)

        def fallback(reason: str) -> NarrativePayload:
            logger.warning("LLM narrative fallback: %s", reason, extra={"fallback_reason": reason})
            return draft.model_copy(update={"fallback_used": True, "fallback_reason": reason})

        context = json.dumps(
            {
                "month": snapshot.report_month,
                "currency": brand.currency,
                "metrics": _aggregates(snapshot, brand),
                "draft": draft.model_dump(),
            },
            sort_keys=True,
        )
        if EMAIL_LIKE_RE.search(context) or "customer_key" in context:
            return fallback("Unsafe prompt context")
        prompt = (
            "Edit the draft for concise executive prose. Return only the complete draft JSON "
            "object with unchanged structure, ratings, owner and target fields. Preserve all "
            "numbers and keep wins and risks to short single lines. Data follows.\n" + context
        )
        client = self.client or HttpxOpenAiCompatibleClient(brand, env=self.env)
        try:
            response = client.complete(prompt)
        except _MissingKey:
            return fallback("Missing API key")
        except Exception:
            # Provider messages can contain authorization headers or response bodies.
            return fallback("LLM request failed")
        try:
            candidate = NarrativePayload.model_validate_json(response)
        except (ValueError, TypeError):
            return fallback("Invalid narrative JSON or schema")
        if (
            candidate.slide_takeaways.keys() != draft.slide_takeaways.keys()
            or EMAIL_LIKE_RE.search(candidate.model_dump_json())
            or any(len(line) > 55 or "\n" in line for line in candidate.wins + candidate.risks)
        ):
            return fallback("Invalid narrative content")
        if verify_numeric_fidelity(candidate, snapshot, brand):
            return fallback("Numeric fidelity mismatch")
        for bullet, original in zip(candidate.impact_bullets, draft.impact_bullets, strict=True):
            bullet.rag = original.rag
        return candidate.model_copy(
            update={
                "engine": "llm",
                "engine_version": self.ENGINE_VERSION,
                "overall_rag": draft.overall_rag,
                "fallback_used": False,
                "fallback_reason": None,
            }
        )
