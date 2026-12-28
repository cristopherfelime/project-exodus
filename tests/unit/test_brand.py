"""Unit tests for ``brand.yaml`` Pydantic v2 schema validation."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from exodus.config.brand import BrandConfigError, load_brand_config, parse_brand_config
from exodus.config.workspace import ClientWorkspace


def _valid_brand_dict(client_slug: str = "demo") -> dict[str, Any]:
    return {
        "schema_version": "1.0.0",
        "client_slug": client_slug,
        "client": {
            "display_name": "Solstice Botanics",
            "website": "https://solsticebotanics.example",
            "logo_path": None,
        },
        "agency": {
            "display_name": "Northstar Growth Studio",
            "logo_path": None,
            "footer_text": "Prepared by Northstar Growth Studio | Confidential",
            "contact_label": "Your Northstar account team",
        },
        "currency": "USD",
        "reporting_timezone": "America/New_York",
        "reporting": {
            "window_start": "2025-12",
            "window_end": "2026-11",
            "default_report_month": "2026-11",
            "comparison": "mom",
        },
        "theme": {
            "font_stack": ["Carlito", "Liberation Sans", "Inter"],
            "colors": {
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
            "chart_palette": ["#1F3A5F", "#E8A33D", "#3C8D7A", "#8E6C8A"],
        },
        "targets": {
            "target_mer": 3.00,
            "gross_margin_pct": 0.60,
            "break_even_roas": None,
            "max_refund_rate": 0.06,
            "max_overlap_ratio": 1.50,
            "target_ncac": 38.00,
            "target_aov": 65.00,
            "rag_tolerance_pct": 0.10,
        },
        "attribution": {
            "brand_terms": ["Solstice", "Solstice Botanics", "solsticebotanics"],
            "meta_attribution_setting": "7-day click or 1-day view",
        },
        "privacy": {"customer_salt_env": "EXODUS_CUSTOMER_SALT"},
        "narrative": {
            "mode": "rules",
            "llm": {
                "provider": None,
                "model": None,
                "api_key_env": "EXODUS_LLM_API_KEY",
                "timeout_s": 30,
                "max_retries": 1,
            },
        },
        "output": {
            "deck_filename": "{client_slug}_{report_month}.pptx",
            "qa_png": True,
        },
    }


def test_parse_valid_brand_config_derives_defaults() -> None:
    raw = _valid_brand_dict()
    del raw["agency"]["footer_text"]
    cfg = parse_brand_config(raw)
    assert cfg.break_even_roas == 1.67
    assert cfg.targets.break_even_roas == 1.67
    assert cfg.agency.footer_text == "Prepared by Northstar Growth Studio"
    assert cfg.attribution.brand_terms == ["solstice", "solstice_botanics", "solsticebotanics"]


def test_extra_forbid_rejects_unknown_top_level_and_nested_keys() -> None:
    raw = _valid_brand_dict()
    raw["dq_overrides"] = {"dq_refund_rate_warn": 0.50}
    with pytest.raises(ValidationError):
        parse_brand_config(raw)

    raw_nested = _valid_brand_dict()
    raw_nested["targets"]["unexpected_target"] = 1.0
    with pytest.raises(ValidationError):
        parse_brand_config(raw_nested)


@pytest.mark.parametrize(
    "mutator",
    [
        lambda d: d.update({"schema_version": "2.0.0"}),
        lambda d: d.update({"schema_version": "1.0"}),
        lambda d: d.update({"client_slug": "con"}),
        lambda d: d.update({"client_slug": "BadSlug"}),
        lambda d: d.update({"currency": "ZZZ"}),
        lambda d: d.update({"currency": "usd"}),
        lambda d: d.update({"reporting_timezone": "Mars/Phobos"}),
        lambda d: d["agency"].update({"contact_label": "alice@agency.example"}),
        lambda d: d["reporting"].update({"window_start": "2026-12", "window_end": "2026-11"}),
        lambda d: d["reporting"].update({"window_start": "2023-01", "window_end": "2026-11"}),
        lambda d: d["reporting"].update({"default_report_month": "2025-11"}),
        lambda d: d["theme"]["colors"].update({"primary": "1F3A5F"}),
        lambda d: d["targets"].update({"gross_margin_pct": 1.0}),
        lambda d: d["targets"].update({"max_overlap_ratio": 0.5}),
        lambda d: d["privacy"].update({"customer_salt_env": "sk-1234567890abcdefghijklmnop"}),
        lambda d: d["narrative"]["llm"].update({"api_key_env": "lowercase_var"}),
        lambda d: d["narrative"]["llm"].update({"api_key_env": "sk-1234567890abcdefghijklmnop"}),
        lambda d: d["output"].update({"deck_filename": "report.pptx"}),
        lambda d: d["output"].update({"deck_filename": "../{client_slug}_{report_month}.pptx"}),
        lambda d: d["client"].update({"logo_path": "../logo.png"}),
        lambda d: d["client"].update({"logo_path": "/abs/logo.png"}),
        lambda d: d["client"].update({"logo_path": "assets/logo.jpg"}),
    ],
)
def test_brand_config_rejects_invalid_fields(mutator: Any) -> None:
    raw = copy.deepcopy(_valid_brand_dict())
    mutator(raw)
    with pytest.raises(ValidationError):
        parse_brand_config(raw)


def test_load_brand_config_checks_file_slug_and_logos(tmp_path: Path) -> None:
    ws = ClientWorkspace("acme", clients_root=tmp_path)
    with pytest.raises(BrandConfigError, match="not found"):
        load_brand_config(ws)

    ws.client_dir.mkdir(parents=True)
    ws.brand_yaml.write_text("- not-a-mapping\n", encoding="utf-8")
    with pytest.raises(BrandConfigError, match="mapping"):
        load_brand_config(ws)

    # Slug mismatch between brand.yaml and directory name.
    ws.brand_yaml.write_text(yaml.safe_dump(_valid_brand_dict("other-slug")), encoding="utf-8")
    with pytest.raises(BrandConfigError, match="does not match"):
        load_brand_config(ws)

    # Missing logo file referenced in brand.yaml.
    with_logo = _valid_brand_dict("acme")
    with_logo["client"]["logo_path"] = "assets/logo.png"
    ws.brand_yaml.write_text(yaml.safe_dump(with_logo), encoding="utf-8")
    with pytest.raises(BrandConfigError, match="does not exist"):
        load_brand_config(ws)

    # Creating the logo makes load_brand_config succeed.
    logo_file = ws.path("assets", "logo.png")
    logo_file.parent.mkdir(parents=True, exist_ok=True)
    logo_file.write_bytes(b"\x89PNG\r\n\x1a\n")
    cfg = load_brand_config(ws)
    assert cfg.client_slug == "acme"
    assert cfg.client.logo_path == "assets/logo.png"
