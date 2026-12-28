"""``brand.yaml`` schema (Pydantic v2 ``BrandConfig``, ``extra="forbid"``).

Field constraints follow docs/DATA_CONTRACTS.md section 4.2 exactly. Per-client
data-quality overrides are deliberately absent in the MVP (thresholds live in
``dbt/dbt_project.yml``).
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    ValidationError,
    field_validator,
    model_validator,
)

from exodus.config.workspace import CLIENT_SLUG_PATTERN, RESERVED_SLUGS

if TYPE_CHECKING:
    from exodus.config.workspace import ClientWorkspace

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"
HEX_COLOR_PATTERN = r"^#[0-9A-Fa-f]{6}$"
ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,63}$")
LITERAL_KEY_RE = re.compile(r"-[A-Za-z0-9]{20,}")
DEFAULT_FONT_STACK = ("Carlito", "Liberation Sans", "Inter")
DEFAULT_META_ATTRIBUTION_SETTING = "7-day click or 1-day view"

# ISO-4217 active alphabetic codes (funds and precious-metal codes excluded).
ISO_4217_CODES: frozenset[str] = frozenset(
    {
        "AED",
        "AFN",
        "ALL",
        "AMD",
        "ANG",
        "AOA",
        "ARS",
        "AUD",
        "AWG",
        "AZN",
        "BAM",
        "BBD",
        "BDT",
        "BGN",
        "BHD",
        "BIF",
        "BMD",
        "BND",
        "BOB",
        "BRL",
        "BSD",
        "BTN",
        "BWP",
        "BYN",
        "BZD",
        "CAD",
        "CDF",
        "CHF",
        "CLP",
        "CNY",
        "COP",
        "CRC",
        "CUC",
        "CUP",
        "CVE",
        "CZK",
        "DJF",
        "DKK",
        "DOP",
        "DZD",
        "EGP",
        "ERN",
        "ETB",
        "EUR",
        "FJD",
        "FKP",
        "GBP",
        "GEL",
        "GHS",
        "GIP",
        "GMD",
        "GNF",
        "GTQ",
        "GYD",
        "HKD",
        "HNL",
        "HTG",
        "HUF",
        "IDR",
        "ILS",
        "INR",
        "IQD",
        "IRR",
        "ISK",
        "JMD",
        "JOD",
        "JPY",
        "KES",
        "KGS",
        "KHR",
        "KMF",
        "KPW",
        "KRW",
        "KWD",
        "KYD",
        "KZT",
        "LAK",
        "LBP",
        "LKR",
        "LRD",
        "LSL",
        "LYD",
        "MAD",
        "MDL",
        "MGA",
        "MKD",
        "MMK",
        "MNT",
        "MOP",
        "MRU",
        "MUR",
        "MVR",
        "MWK",
        "MXN",
        "MYR",
        "MZN",
        "NAD",
        "NGN",
        "NIO",
        "NOK",
        "NPR",
        "NZD",
        "OMR",
        "PAB",
        "PEN",
        "PGK",
        "PHP",
        "PKR",
        "PLN",
        "PYG",
        "QAR",
        "RON",
        "RSD",
        "RUB",
        "RWF",
        "SAR",
        "SBD",
        "SCR",
        "SDG",
        "SEK",
        "SGD",
        "SHP",
        "SLE",
        "SLL",
        "SOS",
        "SRD",
        "SSP",
        "STN",
        "SVC",
        "SYP",
        "SZL",
        "THB",
        "TJS",
        "TMT",
        "TND",
        "TOP",
        "TRY",
        "TTD",
        "TWD",
        "TZS",
        "UAH",
        "UGX",
        "USD",
        "UYU",
        "UZS",
        "VED",
        "VES",
        "VND",
        "VUV",
        "WST",
        "XAF",
        "XCD",
        "XCG",
        "XOF",
        "XPF",
        "YER",
        "ZAR",
        "ZMW",
        "ZWG",
        "ZWL",
    }
)


class BrandConfigError(ValueError):
    """``brand.yaml`` could not be loaded or does not match its workspace."""


def _check_env_var_name(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None
    if len(value) > 64 or LITERAL_KEY_RE.search(value):
        raise ValueError(
            f"{field_name} looks like a literal secret value; it must name an environment "
            "variable (e.g. EXODUS_LLM_API_KEY), never contain the secret itself"
        )
    if not ENV_VAR_NAME_RE.fullmatch(value):
        raise ValueError(f"{field_name} must be an env var name matching {ENV_VAR_NAME_RE.pattern}")
    return value


def _check_relative_logo(value: str | None) -> str | None:
    if value is None:
        return None
    if not value.strip():
        raise ValueError("logo_path must not be blank; use null for a text wordmark")
    posix = PurePosixPath(value.replace("\\", "/"))
    if posix.is_absolute() or re.match(r"^[A-Za-z]:", value):
        raise ValueError("logo_path must be relative to the client directory")
    if ".." in posix.parts:
        raise ValueError("logo_path must not contain '..'")
    if posix.suffix.lower() not in {".png", ".svg"}:
        raise ValueError("logo_path must end in .png or .svg")
    return value


def _month_index(month: str) -> int:
    year, mon = month.split("-")
    return int(year) * 12 + int(mon) - 1


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClientSection(_Strict):
    display_name: str = Field(min_length=1, max_length=80)
    website: HttpUrl | None = None
    logo_path: str | None = None

    _logo = field_validator("logo_path")(classmethod(lambda cls, v: _check_relative_logo(v)))


class AgencySection(_Strict):
    display_name: str = Field(min_length=1, max_length=80)
    logo_path: str | None = None
    footer_text: str | None = Field(default=None, max_length=120)
    contact_label: str | None = Field(default=None, max_length=80)

    _logo = field_validator("logo_path")(classmethod(lambda cls, v: _check_relative_logo(v)))

    @field_validator("contact_label")
    @classmethod
    def _no_email(cls, value: str | None) -> str | None:
        if value is not None and "@" in value:
            raise ValueError("contact_label must be a role label, not an email (no '@' allowed)")
        return value

    @model_validator(mode="after")
    def _default_footer(self) -> Self:
        if self.footer_text is None:
            self.footer_text = f"Prepared by {self.display_name}"[:120]
        return self


class ReportingSection(_Strict):
    window_start: str = Field(pattern=MONTH_PATTERN)
    window_end: str = Field(pattern=MONTH_PATTERN)
    default_report_month: str = Field(pattern=MONTH_PATTERN)
    comparison: Literal["mom"] = "mom"

    @model_validator(mode="after")
    def _window(self) -> Self:
        start = _month_index(self.window_start)
        end = _month_index(self.window_end)
        if start > end:
            raise ValueError("reporting.window_start must be <= reporting.window_end")
        if end - start + 1 > 24:
            raise ValueError("reporting window must span at most 24 months")
        if not start <= _month_index(self.default_report_month) <= end:
            raise ValueError("reporting.default_report_month must fall inside the reporting window")
        return self


class ThemeColors(_Strict):
    primary: str = Field(pattern=HEX_COLOR_PATTERN)
    secondary: str = Field(pattern=HEX_COLOR_PATTERN)
    accent: str = Field(pattern=HEX_COLOR_PATTERN)
    background: str = Field(pattern=HEX_COLOR_PATTERN)
    text: str = Field(pattern=HEX_COLOR_PATTERN)
    muted: str = Field(pattern=HEX_COLOR_PATTERN)
    rag_green: str = Field(pattern=HEX_COLOR_PATTERN)
    rag_amber: str = Field(pattern=HEX_COLOR_PATTERN)
    rag_red: str = Field(pattern=HEX_COLOR_PATTERN)


class ThemeSection(_Strict):
    font_stack: list[str] = Field(
        default_factory=lambda: list(DEFAULT_FONT_STACK), min_length=1, max_length=5
    )
    colors: ThemeColors
    chart_palette: list[str] = Field(
        default_factory=lambda: ["#1F3A5F", "#E8A33D", "#3C8D7A", "#8E6C8A"],
        min_length=2,
        max_length=8,
    )

    @field_validator("font_stack")
    @classmethod
    def _fonts(cls, value: list[str]) -> list[str]:
        if any(not f.strip() for f in value):
            raise ValueError("font_stack entries must be non-blank")
        return value

    @field_validator("chart_palette")
    @classmethod
    def _palette(cls, value: list[str]) -> list[str]:
        for color in value:
            if not re.fullmatch(HEX_COLOR_PATTERN, color):
                raise ValueError(f"chart_palette color {color!r} must match {HEX_COLOR_PATTERN}")
        return value


class TargetsSection(_Strict):
    target_mer: float = Field(gt=0, le=20)
    gross_margin_pct: float = Field(gt=0, lt=1)
    break_even_roas: float | None = Field(default=None, gt=0)
    max_refund_rate: float = Field(gt=0, lt=1)
    max_overlap_ratio: float = Field(default=1.5, ge=1.0, le=3.0)
    target_ncac: float = Field(gt=0)
    target_aov: float | None = Field(default=None, gt=0)
    rag_tolerance_pct: float = Field(default=0.10, gt=0, le=0.5)

    @model_validator(mode="after")
    def _derive_break_even(self) -> Self:
        if self.break_even_roas is None:
            self.break_even_roas = round(1 / self.gross_margin_pct, 2)
        return self


class AttributionSection(_Strict):
    brand_terms: list[str] = Field(min_length=1, max_length=10)
    meta_attribution_setting: str = DEFAULT_META_ATTRIBUTION_SETTING

    @field_validator("brand_terms")
    @classmethod
    def _normalize_terms(cls, value: list[str]) -> list[str]:
        normalized: list[str] = []
        for term in value:
            norm = re.sub(r"[^a-z0-9]+", "_", term.strip().lower()).strip("_")
            if not norm:
                raise ValueError(f"brand term {term!r} is empty after normalization")
            normalized.append(norm)
        return normalized


class PrivacySection(_Strict):
    customer_salt_env: str | None = None

    @field_validator("customer_salt_env")
    @classmethod
    def _salt_env(cls, value: str | None) -> str | None:
        return _check_env_var_name(value, "privacy.customer_salt_env")


class LlmSection(_Strict):
    provider: str | None = None
    model: str | None = None
    api_key_env: str | None = None
    timeout_s: int = Field(default=30, ge=5, le=120)
    max_retries: int = Field(default=1, ge=0, le=3)

    @field_validator("api_key_env")
    @classmethod
    def _api_key_env(cls, value: str | None) -> str | None:
        return _check_env_var_name(value, "narrative.llm.api_key_env")


class NarrativeSection(_Strict):
    mode: Literal["rules", "llm"] = "rules"
    llm: LlmSection = Field(default_factory=LlmSection)


class OutputSection(_Strict):
    deck_filename: str = "{client_slug}_{report_month}.pptx"
    qa_png: bool = True

    @field_validator("deck_filename")
    @classmethod
    def _deck_filename(cls, value: str) -> str:
        if "{client_slug}" not in value or "{report_month}" not in value:
            raise ValueError("deck_filename must contain {client_slug} and {report_month}")
        if not value.endswith(".pptx"):
            raise ValueError("deck_filename must end in .pptx")
        if "/" in value or "\\" in value or ".." in value:
            raise ValueError("deck_filename must be a bare file name")
        return value


class BrandConfig(_Strict):
    """Validated ``brand.yaml`` (contract ``1.x``)."""

    schema_version: str
    client_slug: str = Field(pattern=CLIENT_SLUG_PATTERN)
    client: ClientSection
    agency: AgencySection
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    reporting_timezone: str
    reporting: ReportingSection
    theme: ThemeSection
    targets: TargetsSection
    attribution: AttributionSection
    privacy: PrivacySection = Field(default_factory=PrivacySection)
    narrative: NarrativeSection = Field(default_factory=NarrativeSection)
    output: OutputSection = Field(default_factory=OutputSection)

    @field_validator("schema_version")
    @classmethod
    def _semver(cls, value: str) -> str:
        if not SEMVER_RE.fullmatch(value):
            raise ValueError("schema_version must be semver MAJOR.MINOR.PATCH")
        if int(value.split(".")[0]) != 1:
            raise ValueError("unsupported brand.yaml schema_version major (expected 1)")
        return value

    @field_validator("client_slug")
    @classmethod
    def _slug(cls, value: str) -> str:
        if value in RESERVED_SLUGS:
            raise ValueError(f"client_slug {value!r} is a reserved name")
        return value

    @field_validator("currency")
    @classmethod
    def _currency(cls, value: str) -> str:
        if value not in ISO_4217_CODES:
            raise ValueError(f"currency {value!r} is not an active ISO-4217 code")
        return value

    @field_validator("reporting_timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"reporting_timezone {value!r} is not a valid IANA key") from exc
        return value

    @property
    def break_even_roas(self) -> float:
        """Resolved Break-Even ROAS (explicit value or derived default)."""
        assert self.targets.break_even_roas is not None
        return self.targets.break_even_roas


def parse_brand_config(data: object) -> BrandConfig:
    """Validate an already-parsed mapping into :class:`BrandConfig`."""
    if not isinstance(data, dict):
        raise BrandConfigError("brand.yaml must contain a mapping at the top level")
    return BrandConfig.model_validate(data)


def load_brand_config(workspace: ClientWorkspace) -> BrandConfig:
    """Load ``<client_dir>/brand.yaml`` and enforce workspace consistency.

    Raises :class:`BrandConfigError` for missing files, YAML errors, slug/directory
    mismatches, or missing logo files; Pydantic ``ValidationError`` for schema errors.
    """
    path: Path = workspace.brand_yaml
    if not path.is_file():
        raise BrandConfigError(f"brand.yaml not found at {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise BrandConfigError(f"brand.yaml at {path} is not valid YAML: {exc}") from exc
    try:
        config = parse_brand_config(data)
    except ValidationError:
        raise
    if config.client_slug != workspace.client_slug:
        raise BrandConfigError(
            f"brand.yaml client_slug {config.client_slug!r} does not match the client "
            f"directory name {workspace.client_slug!r} ({path})"
        )
    for label, logo in (
        ("client.logo_path", config.client.logo_path),
        ("agency.logo_path", config.agency.logo_path),
    ):
        if logo is not None:
            resolved = workspace.path(*PurePosixPath(logo.replace("\\", "/")).parts)
            if not resolved.is_file():
                raise BrandConfigError(
                    f"{label} {logo!r} does not exist under {workspace.client_dir}"
                )
    return config
