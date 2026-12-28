"""Offline narrative and provider boundary tests."""

import json

import httpx
import pytest
import yaml

from exodus.config import parse_brand_config
from exodus.demo.generator import _render_brand_yaml
from exodus.marts.snapshot import MartSnapshot
from exodus.narrative import (
    ByokLlmNarrativeAdapter,
    DeterministicRuleEngine,
    compute_kpi_rag,
    compute_overall_rag,
    detect_anomalies,
    verify_numeric_fidelity,
)


@pytest.fixture
def brand():
    return parse_brand_config(yaml.safe_load(_render_brand_yaml("demo")))


@pytest.fixture
def snapshot():
    return MartSnapshot.model_validate(
        dict(
            client_slug="demo",
            report_month="2026-11",
            prior_month="2026-10",
            monthly_kpis=[
                dict(
                    report_month="2026-11",
                    net_sales=245728,
                    valid_orders=4112,
                    mom_net_sales_delta_pct=0.524,
                    mom_valid_orders_delta_pct=0.2,
                    blended_mer=2.66,
                    blended_ncac=33.36,
                    refund_rate_cohort=0.096,
                    overlap_ratio=1.61,
                    total_ad_spend=92400,
                    prev_net_sales=1200000,
                    order_id=987654321,
                    customer_key="never-send",
                    email="private" + "@" + "example.invalid",
                )
            ],
            channel_matrix=[dict(report_month="2026-11", channel="meta", platform_roas=4.3)],
            meta_campaigns=[
                dict(campaign_id="private-id", campaign_name="never-send", spend=245700)
            ],
            google_campaigns=[
                dict(segment="Shopping", spend=500, platform_revenue=1000, clicks=250)
            ],
            product_refund_health=[
                dict(sku="SB-SERUM-01", line_item_net=80000, refund_rate_cohort=0.23)
            ],
            dq=dict(
                overall_status="pass",
                pass_count=40,
                warn_count=0,
                error_count=0,
                skipped_count=0,
                checks=[],
                exclusions={},
            ),
            provenance=dict(
                manifest_path="manifest",
                manifest_sha256="a" * 64,
                dbt_invocation_id="id",
                marts_exported_at="now",
                mart_sha256={},
            ),
        )
    )


@pytest.mark.parametrize(
    ("direction", "values"),
    [("higher_better", (100, 90, 89.99)), ("lower_better", (100, 110, 110.01))],
)
def test_rag_boundaries(direction, values):
    assert [compute_kpi_rag(v, 100, direction, 0.1) for v in values] == ["green", "amber", "red"]
    assert compute_kpi_rag(None, 100, direction, 0.1) == "none"
    assert compute_overall_rag(["green"] * 4) == "green"
    assert compute_overall_rag(["amber", "green"]) == "amber"
    assert compute_overall_rag(["red", "amber", "green"]) == "amber"
    assert compute_overall_rag(["red", "red", "green"]) == "red"


def test_rules(snapshot, brand):
    engine = DeterministicRuleEngine()
    draft = engine.compose(snapshot, brand)
    assert draft == engine.compose(snapshot, brand)
    assert draft.overall_rag == "red"
    assert len(draft.impact_bullets) == 3
    assert "SB-SERUM-01" in draft.impact_bullets[1].text
    assert "1.61x" in draft.impact_bullets[2].text
    assert set(draft.slide_takeaways) == set("345678")
    assert 1 <= len(draft.wins) <= 3 and 1 <= len(draft.risks) <= 3
    assert 3 <= len(draft.next_month_actions) <= 5
    assert any("Shopping" in a.action for a in draft.next_month_actions)
    assert any("holdout" in a.action for a in draft.next_month_actions)
    snapshot.product_refund_health[0]["refund_rate_cohort"] = 0.192
    assert not detect_anomalies(snapshot, brand)


class Stub:
    def __init__(self, result):
        self.result = result
        self.prompt = ""

    def complete(self, prompt):
        self.prompt = prompt
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_valid_edit_and_privacy(snapshot, brand):
    draft = DeterministicRuleEngine().compose(snapshot, brand)
    draft.headline = "Sales +52.4% on 4,112 orders and $245,728 in sales at 2.66x MER."
    client = Stub(draft.model_dump_json())
    result = ByokLlmNarrativeAdapter(client).compose(snapshot, brand)
    assert result.engine == "llm" and not result.fallback_used
    assert result.headline == draft.headline
    for forbidden in (
        "customer_key",
        "never-send",
        "order_id",
        "987654321",
        "@",
        "private-id",
        "email",
    ):
        assert forbidden not in client.prompt
    assert "245728" in client.prompt


def test_fidelity(snapshot, brand):
    draft = DeterministicRuleEngine().compose(snapshot, brand)
    draft.headline = (
        "Nov 14-22, 2026 and 2026-11. Slide 7, day 18, 1-day and 7-day, SB-SERUM-01. "
        "$245.7k $1.2M $245,729 9.6% +52.4% 2.66266x 4,112"
    )
    assert verify_numeric_fidelity(draft, snapshot, brand) == []
    draft.headline = "$245,729.01 2.6627x 9.61% -52.4% 8,888"
    assert len(verify_numeric_fidelity(draft, snapshot, brand)) == 5


@pytest.mark.parametrize(
    "field",
    ["headline", "impact_bullets", "wins", "risks", "slide_takeaways", "next_month_actions"],
)
def test_false_claim_falls_back(snapshot, brand, field):
    draft = DeterministicRuleEngine().compose(snapshot, brand)
    data = draft.model_dump()
    bad = "$999,999"
    if field == "headline":
        data[field] = bad
    elif field in ("wins", "risks"):
        data[field][0] = bad
    elif field == "slide_takeaways":
        data[field]["3"] = bad
    else:
        data[field][0]["text" if field == "impact_bullets" else "action"] = bad
    result = ByokLlmNarrativeAdapter(Stub(json.dumps(data))).compose(snapshot, brand)
    assert result.fallback_used and result.engine == "rules"
    assert "fidelity" in result.fallback_reason
    assert result.headline == draft.headline


@pytest.mark.parametrize(
    "failure",
    ["broken", "{}", httpx.ReadTimeout("private-data"), httpx.HTTPError("private-data"), None],
)
def test_unavailable(snapshot, brand, failure, caplog):
    client = Stub(failure) if failure is not None else None
    result = ByokLlmNarrativeAdapter(client, env={}).compose(snapshot, brand)
    assert result.engine == "rules" and result.fallback_used and result.fallback_reason
    assert result.fallback_reason in caplog.text
    assert "private-data" not in caplog.text + result.model_dump_json()
    if failure is None:
        assert "API key" in result.fallback_reason


def test_provider_transport(snapshot, brand, monkeypatch):
    brand.narrative.llm.api_key_env = "CUSTOM_LLM_KEY"
    env = {
        "CUSTOM_LLM_KEY": "test-only",
        "EXODUS_LLM_PROVIDER": "custom",
        "EXODUS_LLM_BASE_URL": "https://provider.invalid/v1/",
        "EXODUS_LLM_MODEL": "sample",
    }
    requests = []

    def respond(request):
        requests.append(request)
        content = DeterministicRuleEngine().compose(snapshot, brand).model_dump_json()
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(httpx, "HTTPTransport", lambda **kwargs: httpx.MockTransport(respond))
    result = ByokLlmNarrativeAdapter(env=env).compose(snapshot, brand)
    assert result.engine == "llm"
    (request,) = requests
    assert str(request.url) == "https://provider.invalid/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer test-only"
    assert json.loads(request.content)["model"] == "sample"
    assert b"test-only" not in request.content


@pytest.mark.parametrize(
    ("delta", "trend"),
    [(0.467, "grew +46.7% MoM"), (-0.13, "declined -13.0% MoM"), (0.00001, "held flat MoM")],
)
def test_sales_takeaway(snapshot, brand, delta, trend):
    snapshot.monthly_kpis[0]["mom_net_sales_delta_pct"] = delta
    draft = DeterministicRuleEngine().compose(snapshot, brand)
    assert draft.slide_takeaways["3"] == f"Net Sales {trend} on $92,400 in ad spend."
