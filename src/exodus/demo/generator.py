"""Deterministic 12-month synthetic demo generator for Solstice Botanics (``demo``).

Generates ``brand.yaml``, ``seeds/campaign_utm_map.csv``, and the three raw CSV
exports (``raw/shopify_orders.csv``, ``raw/meta_ads.csv``, ``raw/google_ads.csv``)
using ``numpy.random.Generator(PCG64)`` with four independent streams spawned from
``SeedSequence(seed).spawn(4)`` (customers, orders, meta, google).

See docs/DATA_CONTRACTS.md section 2 for the complete catalog, campaign roster,
seasonal cadence, planted CSV warts (W01-W21), and November anomalies (A1-A4).
"""

from __future__ import annotations

import csv
import hashlib
import io
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from exodus.config.workspace import ClientWorkspace

DEFAULT_DEMO_SEED = 20261101
REPORTING_TZ = ZoneInfo("America/New_York")
UTC_TZ = ZoneInfo("UTC")

WINDOW_START = date(2025, 12, 1)
WINDOW_END = date(2026, 11, 30)

SERUM_SKU = "SB-SERUM-01"
KIT_SKU = "SB-KIT-01"
SPF_SKU = "SB-SPF-01"
SPIKE_DATE = date(2026, 11, 18)
BATCH_DEFECT_START = date(2026, 11, 14)
BATCH_DEFECT_END = date(2026, 11, 22)


@dataclass(frozen=True)
class SkuSpec:
    sku: str
    name: str
    price_cents: int
    base_weight: float


SKU_CATALOG: tuple[SkuSpec, ...] = (
    SkuSpec("SB-SERUM-01", "Vitamin C Glow Serum", 4800, 0.24),
    SkuSpec("SB-CLNSR-01", "Gentle Botanical Cleanser", 2600, 0.16),
    SkuSpec("SB-MOIST-01", "Daily Barrier Moisturizer", 3800, 0.15),
    SkuSpec("SB-SPF-01", "Mineral Sunscreen SPF 30", 3200, 0.11),
    SkuSpec("SB-EYE-01", "Peptide Eye Cream", 4200, 0.09),
    SkuSpec("SB-OIL-01", "Rosehip Facial Oil", 3600, 0.08),
    SkuSpec("SB-MASK-01", "Clay Detox Mask", 2900, 0.07),
    SkuSpec("SB-KIT-01", "Ritual Starter Kit", 8900, 0.06),
    SkuSpec("SB-LIP-01", "Botanical Lip Balm Trio", 1800, 0.04),
)


@dataclass(frozen=True)
class MonthPlan:
    month: str
    valid_orders: int
    total_ad_spend: float
    meta_share: float
    meta_roas: float
    google_roas: float
    promo_code: str | None
    promo_order_share: float
    promo_rate: float
    new_customer_share: float


MONTH_PLANS: tuple[MonthPlan, ...] = (
    MonthPlan("2025-12", 3610, 78000.0, 0.6295, 4.35, 4.18, "HOLIDAY15", 0.34, 0.15, 0.88),
    MonthPlan("2026-01", 2410, 50000.0, 0.6300, 3.72, 4.28, "NEWYEAR10", 0.18, 0.10, 0.60),
    MonthPlan("2026-02", 2300, 48000.0, 0.6292, 3.68, 4.24, "GLOW15", 0.26, 0.15, 0.59),
    MonthPlan("2026-03", 2490, 50500.0, 0.6297, 3.82, 4.35, "WELCOME10", 0.16, 0.10, 0.58),
    MonthPlan("2026-04", 2540, 51000.0, 0.6294, 3.85, 4.38, "WELCOME10", 0.16, 0.10, 0.58),
    MonthPlan("2026-05", 2570, 51500.0, 0.6291, 3.88, 4.40, "MOM20", 0.28, 0.20, 0.59),
    MonthPlan("2026-06", 2040, 44000.0, 0.6295, 3.56, 4.12, "SUMMER10", 0.18, 0.10, 0.56),
    MonthPlan("2026-07", 1830, 40000.0, 0.6300, 3.48, 4.05, "SUMMER10", 0.18, 0.10, 0.55),
    MonthPlan("2026-08", 1940, 42000.0, 0.6310, 3.52, 4.08, "WELCOME10", 0.17, 0.10, 0.56),
    MonthPlan("2026-09", 2360, 48000.0, 0.6292, 3.80, 4.32, "FALL10", 0.18, 0.10, 0.58),
    MonthPlan("2026-10", 2618, 52600.0, 0.6350, 3.88, 4.55, "WELCOME10", 0.18, 0.10, 0.59),
    MonthPlan("2026-11", 4112, 92400.0, 0.6310, 4.18, 4.46, "BFCM20", 0.44, 0.16, 0.66),
)
MONTH_PLAN_BY_KEY: dict[str, MonthPlan] = {p.month: p for p in MONTH_PLANS}


@dataclass(frozen=True)
class MetaCampaignSpec:
    campaign_id: str
    name: str
    utm_campaign_norm: str
    segment: str
    notes: str
    start_date: date
    end_date: date
    base_share: float
    roas_mult: float
    ctr: float
    cpm: float


META_CAMPAIGNS: tuple[MetaCampaignSpec, ...] = (
    MetaCampaignSpec(
        "120210000000000101",
        "SB - Prospecting - Advantage+ Shopping",
        "sb_meta_asc_prospecting",
        "Prospecting",
        "Evergreen ASC prospecting",
        WINDOW_START,
        WINDOW_END,
        0.52,
        0.96,
        0.0118,
        14.80,
    ),
    MetaCampaignSpec(
        "120210000000000102",
        "SB - Prospecting - UGC Serum",
        "sb_meta_ugc_serum",
        "Prospecting",
        "Evergreen UGC serum prospecting",
        WINDOW_START,
        WINDOW_END,
        0.29,
        0.94,
        0.0126,
        13.60,
    ),
    MetaCampaignSpec(
        "120210000000000103",
        "SB - Retargeting - DPA 30d",
        "sb_meta_dpa_30d",
        "Retargeting",
        "30-day dynamic product retargeting",
        WINDOW_START,
        WINDOW_END,
        0.19,
        1.15,
        0.0168,
        18.20,
    ),
    MetaCampaignSpec(
        "120210000000000104",
        "Holiday 2025 - Gift Kits",
        "holiday_2025_gift_kits",
        "Seasonal",
        "UTM includes pipe delimiter in holiday flight",
        date(2025, 12, 1),
        date(2025, 12, 31),
        0.26,
        1.08,
        0.0138,
        16.10,
    ),
    MetaCampaignSpec(
        "120210000000000105",
        "BFCM 2026 - Serum Launch",
        "bfcm_serum_launch",
        "Seasonal",
        "UTM omits year and hyphen",
        date(2026, 11, 13),
        date(2026, 11, 30),
        0.42,
        1.08,
        0.0141,
        16.40,
    ),
)


@dataclass(frozen=True)
class GoogleCampaignSpec:
    campaign_id: str
    name: str
    campaign_type: str
    utm_campaign_norm: str
    segment: str
    notes: str
    spend_share: float
    roas_mult: float
    cpc: float
    ctr: float


GOOGLE_CAMPAIGNS: tuple[GoogleCampaignSpec, ...] = (
    GoogleCampaignSpec(
        "21000000001",
        "SB_Brand_Search_Exact",
        "Search",
        "sb_brand_search_exact",
        "Brand",
        "Exact match brand terms",
        0.123,
        2.125,
        0.62,
        0.0920,
    ),
    GoogleCampaignSpec(
        "21000000002",
        "SB_NonBrand_Search_Serum",
        "Search",
        "sb_nonbrand_search_serum",
        "Non-Brand",
        "High-intent serum keywords",
        0.200,
        0.651,
        1.85,
        0.0420,
    ),
    GoogleCampaignSpec(
        "21000000003",
        "SB_NonBrand_Search_Skincare",
        "Search",
        "nonbrand_skincare",
        "Non-Brand",
        "UTM renamed mid-flight to nonbrand-skincare",
        0.149,
        0.597,
        1.82,
        0.0365,
    ),
    GoogleCampaignSpec(
        "21000000004",
        "SB_Shopping_Standard",
        "Shopping",
        "sb_shopping_standard",
        "Shopping",
        "Standard Shopping feed",
        0.252,
        1.020,
        0.91,
        0.0225,
    ),
    GoogleCampaignSpec(
        "21000000005",
        "SB_PMax_AllProducts",
        "Performance Max",
        "sb_pmax_allproducts",
        "PMax",
        "Performance Max full catalog",
        0.276,
        0.948,
        0.77,
        0.0260,
    ),
)


def _all_window_dates() -> list[date]:
    days = (WINDOW_END - WINDOW_START).days + 1
    return [WINDOW_START + timedelta(days=i) for i in range(days)]


def _month_key(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def _write_text_and_sha256(path: Path, text: str, *, encoding: str = "utf-8") -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = text.encode(encoding)
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def _render_brand_yaml(client_slug: str) -> str:
    return (
        "# Contract version for this file; validated by exodus.config.BrandConfig (Pydantic v2).\n"
        'schema_version: "1.0.0"\n'
        "\n"
        "# Must equal the parent directory name under <clients_root>.\n"
        f"client_slug: {client_slug}\n"
        "\n"
        "client:\n"
        '  display_name: "Solstice Botanics"\n'
        '  website: "https://solsticebotanics.example"\n'
        "  logo_path: null\n"
        "\n"
        "agency:\n"
        '  display_name: "Northstar Growth Studio"\n'
        "  logo_path: null\n"
        '  footer_text: "Prepared by Northstar Growth Studio | Confidential"\n'
        '  contact_label: "Your Northstar account team"\n'
        "\n"
        "currency: USD\n"
        "reporting_timezone: America/New_York\n"
        "\n"
        "reporting:\n"
        '  window_start: "2025-12"\n'
        '  window_end: "2026-11"\n'
        '  default_report_month: "2026-11"\n'
        "  comparison: mom\n"
        "\n"
        "theme:\n"
        '  font_stack: ["Carlito", "Liberation Sans", "Inter"]\n'
        "  colors:\n"
        '    primary: "#1F3A5F"\n'
        '    secondary: "#E8A33D"\n'
        '    accent: "#3C8D7A"\n'
        '    background: "#FFFFFF"\n'
        '    text: "#1A1A1A"\n'
        '    muted: "#6B7280"\n'
        '    rag_green: "#2E7D32"\n'
        '    rag_amber: "#F9A825"\n'
        '    rag_red: "#C62828"\n'
        '  chart_palette: ["#1F3A5F", "#E8A33D", "#3C8D7A", "#8E6C8A"]\n'
        "\n"
        "targets:\n"
        "  target_mer: 3.00\n"
        "  gross_margin_pct: 0.60\n"
        "  break_even_roas: null\n"
        "  max_refund_rate: 0.06\n"
        "  max_overlap_ratio: 1.50\n"
        "  target_ncac: 38.00\n"
        "  target_aov: 65.00\n"
        "  rag_tolerance_pct: 0.10\n"
        "\n"
        "attribution:\n"
        '  brand_terms: ["solstice", "solstice_botanics", "solsticebotanics"]\n'
        '  meta_attribution_setting: "7-day click or 1-day view"\n'
        "\n"
        "privacy:\n"
        "  customer_salt_env: EXODUS_CUSTOMER_SALT\n"
        "\n"
        "narrative:\n"
        "  mode: rules\n"
        "  llm:\n"
        "    provider: null\n"
        "    model: null\n"
        "    api_key_env: EXODUS_LLM_API_KEY\n"
        "    timeout_s: 30\n"
        "    max_retries: 1\n"
        "\n"
        "output:\n"
        '  deck_filename: "{client_slug}_{report_month}.pptx"\n'
        "  qa_png: true\n"
    )


def _render_campaign_utm_map_csv() -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "channel",
            "platform_campaign_id",
            "platform_campaign_name",
            "utm_source_norm",
            "utm_medium_norm",
            "utm_campaign_norm",
            "segment",
            "notes",
        ]
    )
    for mc in META_CAMPAIGNS:
        writer.writerow(
            [
                "meta",
                mc.campaign_id,
                mc.name,
                "meta",
                "paid_social",
                mc.utm_campaign_norm,
                mc.segment,
                mc.notes,
            ]
        )
    for gc in GOOGLE_CAMPAIGNS:
        writer.writerow(
            [
                "google",
                gc.campaign_id,
                gc.name,
                "google",
                "cpc",
                gc.utm_campaign_norm,
                gc.segment,
                gc.notes,
            ]
        )
    return buf.getvalue()


def _build_smooth_channel_daily_spend(
    dates: list[date],
    monthly_targets: dict[str, float],
    rng: np.random.Generator,
) -> list[float]:
    """Build a 365-day channel spend curve respecting monthly totals, <40% DoD, and <2.8 sigma."""
    month_indices: dict[str, list[int]] = {}
    for idx, d in enumerate(dates):
        month_indices.setdefault(_month_key(d), []).append(idx)

    # Start with per-day base rate from monthly daily averages, then smoothly interpolate
    # across month boundaries and apply a gentle Nov 20..27 BFCM ramp.
    raw = np.zeros(len(dates), dtype=np.float64)
    for mk, idxs in month_indices.items():
        daily_avg = monthly_targets[mk] / len(idxs)
        for i in idxs:
            raw[i] = daily_avg

    # Shape intra-month curves for holiday Dec and BFCM Nov before smoothing.
    for idx, d in enumerate(dates):
        if d.year == 2025 and d.month == 12:
            if d.day <= 3:
                raw[idx] *= 1.15 - 0.04 * (d.day - 1)
            elif 10 <= d.day <= 20:
                raw[idx] *= 1.12
            elif d.day >= 25:
                # Taper smoothly toward Jan daily rate.
                t = (d.day - 24) / 7.0
                jan_avg = monthly_targets["2026-01"] / 31.0
                dec_avg = monthly_targets["2025-12"] / 31.0
                raw[idx] = dec_avg * (1.0 - 0.65 * t) + jan_avg * (0.65 * t)
        elif d.year == 2026 and d.month == 10 and d.day >= 22:
            # Gentle pre-November lift so Nov 1 transition stays well under 3 sigma.
            t = (d.day - 21) / 10.0
            raw[idx] *= 1.0 + 0.16 * t
        elif d.year == 2026 and d.month == 11:
            # Smooth convex ramp across November peaking on Nov 27 (Black Friday),
            # keeping day-over-day steps strictly below +20%.
            if d.day <= 12:
                raw[idx] *= 0.68 + 0.022 * (d.day - 1)
            elif d.day <= 19:
                raw[idx] *= 0.94 + 0.025 * (d.day - 13)
            elif d.day <= 27:
                # 2026-11-20 .. 2026-11-27 ramp in smooth ~4.5% daily steps.
                raw[idx] *= 1.12 * (1.045 ** (d.day - 20))
            else:
                # Nov 28-30 stays strong through Cyber Monday.
                raw[idx] *= 1.48 - 0.04 * (d.day - 28)

    # Apply a 5-day moving average to smooth month boundaries.
    kernel = np.array([0.12, 0.22, 0.32, 0.22, 0.12], dtype=np.float64)
    padded = np.pad(raw, 2, mode="edge")
    smooth = np.convolve(padded, kernel, mode="valid")

    # Add realistic weekly cadence + bounded random noise (~7-9% stddev so trailing 28d
    # stddev is healthy and gentle ramps never exceed 3.0 sigma).
    dow_pattern = np.array([0.96, 0.97, 0.99, 1.02, 1.07, 1.05, 0.94], dtype=np.float64)
    noise = rng.normal(0.0, 0.055, size=len(dates))
    noise = np.clip(noise, -0.11, 0.11)
    for idx, d in enumerate(dates):
        smooth[idx] *= dow_pattern[d.weekday()] * (1.0 + noise[idx])

    # Normalize each month to hit exact target, then enforce DoD <= 0.34 and z-score <= 2.65.
    arr = smooth.copy()
    for _ in range(8):
        for mk, idxs in month_indices.items():
            cur_sum = float(arr[idxs].sum())
            if cur_sum > 0:
                arr[idxs] *= monthly_targets[mk] / cur_sum

        # Enforce consecutive day-over-day bounds (< 0.35, strictly below 0.40 and 0.50).
        for i in range(1, len(arr)):
            lo = arr[i - 1] * 0.72
            hi = arr[i - 1] * 1.32
            if arr[i] < lo:
                arr[i] = lo
            elif arr[i] > hi:
                arr[i] = hi

        # Enforce trailing 28-day z-score <= 2.60 (strictly below 3.00).
        for i in range(3, len(arr)):
            win = arr[max(0, i - 28) : i]
            mean = float(win.mean())
            std = float(win.std(ddof=1))
            if std > 0:
                z = (arr[i] - mean) / std
                if z > 2.55:
                    arr[i] = mean + 2.50 * std
                elif z < -2.55:
                    arr[i] = max(10.0, mean - 2.50 * std)

    # Final gentle per-month scale only if drift > 1.5%, while re-checking z/DoD.
    for mk, idxs in month_indices.items():
        cur_sum = float(arr[idxs].sum())
        target = monthly_targets[mk]
        ratio = target / cur_sum
        if abs(ratio - 1.0) > 0.015:
            # Blend halfway toward target to preserve smoothness.
            arr[idxs] *= 1.0 + 0.7 * (ratio - 1.0)

    # Final verification clamp so neither DoD >= 0.40 nor |z| >= 2.85 can ever happen.
    for i in range(1, len(arr)):
        arr[i] = float(np.clip(arr[i], arr[i - 1] * 0.68, arr[i - 1] * 1.36))
    for i in range(3, len(arr)):
        win = arr[max(0, i - 28) : i]
        mean = float(win.mean())
        std = float(win.std(ddof=1))
        if std > 0:
            z = (arr[i] - mean) / std
            if z > 2.75:
                arr[i] = mean + 2.70 * std
            elif z < -2.75:
                arr[i] = max(10.0, mean - 2.70 * std)

    return [round(float(x), 2) for x in arr]


def _format_money_us(amount: float) -> str:
    return f"${amount:,.2f}"


def _format_int_us(value: int) -> str:
    return f"{value:,d}"


def _generate_meta_csv(dates: list[date], rng_meta: np.random.Generator) -> str:
    """Generate ``raw/meta_ads.csv`` using only the independent ``meta`` PRNG stream."""
    monthly_meta_targets = {p.month: p.total_ad_spend * p.meta_share for p in MONTH_PLANS}
    daily_meta_totals = _build_smooth_channel_daily_spend(dates, monthly_meta_targets, rng_meta)

    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "Reporting starts",
            "Reporting ends",
            "Campaign name",
            "Campaign ID",
            "Attribution setting",
            "Amount spent (USD)",
            "Impressions",
            "Reach",
            "Link clicks",
            "Purchases",
            "Purchase conversion value",
            "Purchase ROAS (return on ad spend)",
        ]
    )

    total_spend = 0.0
    total_impr = 0
    total_reach = 0
    total_clicks = 0
    total_purchases = 0.0
    total_conv_val = 0.0

    # Plan zero-delivery campaign rows (~2% of active rows, W13) when >=2 campaigns run.
    for day_idx, d in enumerate(dates):
        mk = _month_key(d)
        plan = MONTH_PLAN_BY_KEY[mk]
        day_total = daily_meta_totals[day_idx]
        active = [c for c in META_CAMPAIGNS if c.start_date <= d <= c.end_date]

        # Decide if one secondary campaign has a zero-delivery day (~2% of rows -> ~6% of days).
        zero_camp_idx: int | None = None
        if len(active) >= 2 and float(rng_meta.random()) < 0.07:
            # Pick a non-primary campaign (index >= 1) so daily total is redistributed cleanly.
            zero_camp_idx = int(rng_meta.integers(1, len(active)))

        # Compute spend weights for delivering campaigns.
        raw_weights = []
        for idx, camp in enumerate(active):
            if idx == zero_camp_idx:
                raw_weights.append(0.0)
            else:
                jitter = float(rng_meta.uniform(0.92, 1.08))
                raw_weights.append(camp.base_share * jitter)
        weight_sum = sum(raw_weights)
        spends = [round(day_total * w / weight_sum, 2) for w in raw_weights]
        # Absorb rounding on the first delivering campaign so daily total matches exactly.
        first_delivering = next(i for i, w in enumerate(raw_weights) if w > 0)
        spends[first_delivering] = round(spends[first_delivering] + (day_total - sum(spends)), 2)

        # Normalize campaign roas_mult weighted by spends so daily average ROAS hits plan.meta_roas.
        weighted_mult = sum(
            spends[i] * active[i].roas_mult for i in range(len(active)) if spends[i] > 0
        ) / max(day_total, 0.01)

        day_str = d.isoformat()
        for idx, camp in enumerate(active):
            spend = spends[idx]
            if spend <= 0.0:
                writer.writerow(
                    [
                        day_str,
                        day_str,
                        camp.name,
                        camp.campaign_id,
                        "7-day click or 1-day view",
                        "0.00",
                        "--",
                        "--",
                        "--",
                        "--",
                        "--",
                        "--",
                    ]
                )
                continue

            roas_jitter = float(rng_meta.uniform(0.95, 1.05))
            camp_roas = plan.meta_roas * (camp.roas_mult / weighted_mult) * roas_jitter
            conv_val = round(spend * camp_roas, 2)
            cpm_jitter = float(rng_meta.uniform(0.92, 1.08))
            impressions = max(100, int(round(spend / (camp.cpm * cpm_jitter) * 1000.0)))
            reach = max(80, int(round(impressions * float(rng_meta.uniform(0.72, 0.86)))))
            clicks = max(
                5, int(round(impressions * camp.ctr * float(rng_meta.uniform(0.90, 1.10))))
            )
            avg_order_val = 66.5 if mk != "2026-11" else 68.5
            purchases = round(conv_val / (avg_order_val * float(rng_meta.uniform(0.96, 1.04))), 2)
            roas_reported = round(conv_val / spend, 2) if spend > 0 else 0.0

            total_spend += spend
            total_impr += impressions
            total_reach += reach
            total_clicks += clicks
            total_purchases += purchases
            total_conv_val += conv_val

            writer.writerow(
                [
                    day_str,
                    day_str,
                    camp.name,
                    camp.campaign_id,
                    "7-day click or 1-day view",
                    f"{spend:.2f}",
                    str(impressions),
                    str(reach),
                    str(clicks),
                    f"{purchases:.2f}",
                    f"{conv_val:.2f}",
                    f"{roas_reported:.2f}",
                ]
            )

    # W14: 1 trailing summary row with blank Campaign ID and blank dates.
    overall_roas = round(total_conv_val / total_spend, 2) if total_spend > 0 else 0.0
    writer.writerow(
        [
            "",
            "",
            "Total",
            "",
            "7-day click or 1-day view",
            f"{total_spend:.2f}",
            str(total_impr),
            str(total_reach),
            str(total_clicks),
            f"{total_purchases:.2f}",
            f"{total_conv_val:.2f}",
            f"{overall_roas:.2f}",
        ]
    )
    return buf.getvalue()


def _generate_google_csv(dates: list[date], rng_goog: np.random.Generator) -> str:
    """Generate ``raw/google_ads.csv`` with BOM, 2-line preamble, formatted cells, Total rows."""
    monthly_google_targets = {p.month: p.total_ad_spend * (1.0 - p.meta_share) for p in MONTH_PLANS}
    daily_google_totals = _build_smooth_channel_daily_spend(dates, monthly_google_targets, rng_goog)

    buf = io.StringIO(newline="")
    # W16: 2-line metadata preamble before the CSV header on line 2.
    buf.write("Campaign performance report\n")
    buf.write('"December 1, 2025 - November 30, 2026"\n')

    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "Day",
            "Campaign ID",
            "Campaign",
            "Campaign type",
            "Currency code",
            "Cost",
            "Impressions",
            "Clicks",
            "CTR",
            "Conversions",
            "Conv. value",
            "Conv. rate",
        ]
    )

    total_cost = 0.0
    total_impr = 0
    total_clicks = 0
    total_conv = 0.0
    total_conv_val = 0.0

    for day_idx, d in enumerate(dates):
        mk = _month_key(d)
        plan = MONTH_PLAN_BY_KEY[mk]
        day_total = daily_google_totals[day_idx]

        raw_weights = [
            c.spend_share * float(rng_goog.uniform(0.93, 1.07)) for c in GOOGLE_CAMPAIGNS
        ]
        w_sum = sum(raw_weights)
        spends = [round(day_total * w / w_sum, 2) for w in raw_weights]
        spends[0] = round(spends[0] + (day_total - sum(spends)), 2)

        weighted_mult = sum(
            spends[i] * GOOGLE_CAMPAIGNS[i].roas_mult for i in range(len(GOOGLE_CAMPAIGNS))
        ) / max(day_total, 0.01)

        day_str = d.isoformat()
        for idx, camp in enumerate(GOOGLE_CAMPAIGNS):
            cost = spends[idx]
            roas_jitter = float(rng_goog.uniform(0.95, 1.05))
            camp_roas = plan.google_roas * (camp.roas_mult / weighted_mult) * roas_jitter
            conv_val = round(cost * camp_roas, 2)
            cpc_jitter = camp.cpc * float(rng_goog.uniform(0.93, 1.07))
            clicks = max(5, int(round(cost / cpc_jitter)))
            ctr_jitter = camp.ctr * float(rng_goog.uniform(0.92, 1.08))
            impressions = max(clicks * 2, int(round(clicks / ctr_jitter)))
            ctr_pct = (clicks / impressions) * 100.0
            avg_order_val = 66.5 if mk != "2026-11" else 68.5
            conversions = round(conv_val / (avg_order_val * float(rng_goog.uniform(0.96, 1.04))), 2)
            conv_rate_pct = (conversions / clicks) * 100.0 if clicks > 0 else 0.0

            total_cost += cost
            total_impr += impressions
            total_clicks += clicks
            total_conv += conversions
            total_conv_val += conv_val

            writer.writerow(
                [
                    day_str,
                    camp.campaign_id,
                    camp.name,
                    camp.campaign_type,
                    "USD",
                    _format_money_us(cost),
                    _format_int_us(impressions),
                    _format_int_us(clicks),
                    f"{ctr_pct:.2f}%",
                    f"{conversions:,.2f}",
                    _format_money_us(conv_val),
                    f"{conv_rate_pct:.2f}%",
                ]
            )

    # W19: trailing Total: Campaigns and Total: Account summary rows.
    tot_ctr = (total_clicks / total_impr) * 100.0 if total_impr > 0 else 0.0
    tot_cvr = (total_conv / total_clicks) * 100.0 if total_clicks > 0 else 0.0
    for label in ("Total: Campaigns", "Total: Account"):
        writer.writerow(
            [
                label,
                "--",
                "--",
                "--",
                "USD",
                _format_money_us(total_cost),
                _format_int_us(total_impr),
                _format_int_us(total_clicks),
                f"{tot_ctr:.2f}%",
                f"{total_conv:,.2f}",
                _format_money_us(total_conv_val),
                f"{tot_cvr:.2f}%",
            ]
        )

    return buf.getvalue()


def _sku_weights_for_day(d: date) -> np.ndarray:
    weights = np.array([s.base_weight for s in SKU_CATALOG], dtype=np.float64)
    for i, spec in enumerate(SKU_CATALOG):
        if spec.sku == SPF_SKU and d.month in (6, 7, 8):
            weights[i] *= 1.6
        elif spec.sku == KIT_SKU and d.month in (11, 12):
            weights[i] *= 2.5
        elif spec.sku == SERUM_SKU and d.year == 2026 and d.month == 11:
            # Elevated serum mix during the November serum launch and Nov 14-22 batch window.
            if d == SPIKE_DATE:
                weights[i] *= 1.45
            elif BATCH_DEFECT_START <= d <= BATCH_DEFECT_END:
                weights[i] *= 1.32
            else:
                weights[i] *= 1.18
    return weights / weights.sum()


def _daily_order_counts(
    dates: list[date], rng_ord: np.random.Generator
) -> tuple[dict[date, int], dict[date, int], dict[date, int]]:
    """Return per-day counts for (valid, voided, pending) orders across the 12-month window."""
    by_month: dict[str, list[date]] = {}
    for d in dates:
        by_month.setdefault(_month_key(d), []).append(d)

    valid_counts: dict[date, int] = {}
    voided_counts: dict[date, int] = {}
    pending_counts: dict[date, int] = {}

    dow_weights = np.array([0.96, 0.97, 0.99, 1.02, 1.08, 1.06, 0.92], dtype=np.float64)

    for mk, mdays in by_month.items():
        plan = MONTH_PLAN_BY_KEY[mk]
        w = np.array([dow_weights[d.weekday()] for d in mdays], dtype=np.float64)
        for i, d in enumerate(mdays):
            if d == date(2025, 12, 1):
                w[i] *= 1.35
            elif d.year == 2025 and d.month == 12 and 10 <= d.day <= 20:
                w[i] *= 1.18
            elif (d.year == 2026 and d.month == 2 and 10 <= d.day <= 14) or (
                d.year == 2026 and d.month == 5 and 5 <= d.day <= 10
            ):
                w[i] *= 1.15
            elif d.year == 2026 and d.month == 11:
                if d.day <= 13:
                    w[i] *= 0.69
                elif 14 <= d.day <= 22:
                    w[i] *= 1.18
                elif d.day <= 25:
                    w[i] *= 1.15
                elif d.day == 26:
                    w[i] *= 1.25
                elif d.day == 27:
                    w[i] *= 1.55
                else:
                    w[i] *= 1.40

        w *= rng_ord.uniform(0.93, 1.07, size=len(mdays))
        probs = w / w.sum()
        v_alloc = rng_ord.multinomial(plan.valid_orders, probs)

        # W02: ~0.8% voided across the month; W03: ~0.5% pending in last 3 days of month.
        n_voided = max(1, int(round(plan.valid_orders * 0.008)))
        n_pending = max(1, int(round(plan.valid_orders * 0.005)))
        void_alloc = rng_ord.multinomial(n_voided, probs)
        pend_last3 = rng_ord.multinomial(n_pending, np.array([0.25, 0.35, 0.40]))

        for i, d in enumerate(mdays):
            valid_counts[d] = int(v_alloc[i])
            voided_counts[d] = int(void_alloc[i])
            pending_counts[d] = 0
        for offset, d in enumerate(mdays[-3:]):
            pending_counts[d] = int(pend_last3[offset])

    return valid_counts, voided_counts, pending_counts


def _build_landing_site(d: date, rng_ord: np.random.Generator) -> str:
    """Emit realistic messy Landing Site values covering warts W05-W09, W15, W20, W21."""
    r = float(rng_ord.random())
    # W08: ~22% direct/organic (blank or no-query path).
    if r < 0.12:
        return ""
    if r < 0.22:
        return str(rng_ord.choice(["/pages/about", "/collections/skincare", "/pages/ingredients"]))

    # W21: ~6% unmapped (~4.8% unmapped paid + ~1.2% klaviyo/other_utm).
    if r < 0.268:
        src = "fb" if float(rng_ord.random()) < 0.5 else "google"
        med = "paid_social" if src == "fb" else "cpc"
        return f"/?utm_source={src}&utm_medium={med}&utm_campaign=test_creative_v2"
    if r < 0.280:
        return "/?utm_source=klaviyo&utm_medium=email&utm_campaign=weekly_newsletter"

    # Remaining ~72% mapped paid UTMs (~60% Meta, ~40% Google).
    is_meta = float(rng_ord.random()) < 0.60
    wart_roll = float(rng_ord.random())

    if is_meta:
        active_meta = [c for c in META_CAMPAIGNS if c.start_date <= d <= c.end_date]
        weights = np.array([c.base_share for c in active_meta], dtype=np.float64)
        weights /= weights.sum()
        camp = active_meta[int(rng_ord.choice(len(active_meta), p=weights))]

        # W15 & W06: specific messy UTM variants for seasonal campaigns.
        if camp.campaign_id == "120210000000000105":
            if wart_roll < 0.35:
                return (
                    "/collections/all?utm_source=ig&utm_medium=Paid%20Social"
                    "&utm_campaign=BFCM%20Serum%20Launch"
                )
            if wart_roll < 0.55:
                return (
                    "https://solsticebotanics.example/products/vitamin-c-glow-serum"
                    "?utm_source=fb&utm_campaign=BFCM+Serum+Launch"
                )
            return (
                "/products/vitamin-c-glow-serum?utm_source=facebook"
                "&utm_medium=paid_social&utm_campaign=bfcm_serum_launch"
            )
        if camp.campaign_id == "120210000000000104":
            if wart_roll < 0.50:
                return (
                    "https://solsticebotanics.example/"
                    "?utm_source=fb&utm_campaign=Holiday+2025+%7C+Gift+Kits"
                )
            return (
                "/?utm_source=instagram&utm_medium=paid_social&utm_campaign=holiday_2025_gift_kits"
            )

        # Evergreen Meta campaigns with W05/W06/W07/W09 warts.
        if wart_roll < 0.14:
            # W09 alias source + W06 %20 space
            src = str(rng_ord.choice(["fb", "ig", "instagram"]))
            return (
                f"/collections/all?utm_source={src}&utm_medium=Paid%20Social"
                f"&utm_campaign={camp.utm_campaign_norm}"
            )
        if wart_roll < 0.24:
            # W05 mixed-case keys & values
            return (
                f"/?UTM_Source=Facebook&UTM_Medium=Paid_Social"
                f"&UTM_Campaign={camp.utm_campaign_norm.upper()}"
            )
        if wart_roll < 0.255:
            # W07 double-encoded %2520 trailing space
            return (
                f"/?utm_source=meta&utm_medium=paid_social"
                f"&utm_campaign={camp.utm_campaign_norm}%2520"
            )
        return (
            "/products/vitamin-c-glow-serum?utm_source=facebook"
            f"&utm_medium=paid_social&utm_campaign={camp.utm_campaign_norm}"
        )

    # Google mapped paid UTMs.
    g_weights = np.array([c.spend_share for c in GOOGLE_CAMPAIGNS], dtype=np.float64)
    g_weights /= g_weights.sum()
    gcamp = GOOGLE_CAMPAIGNS[int(rng_ord.choice(len(GOOGLE_CAMPAIGNS), p=g_weights))]

    # W20: SB_NonBrand_Search_Skincare -> utm_campaign=nonbrand-skincare
    if gcamp.campaign_id == "21000000003":
        if wart_roll < 0.20:
            return "/?UTM_Source=Google&UTM_Medium=CPC&utm_campaign=nonbrand-skincare"
        if wart_roll < 0.35:
            return "/?utm_source=adwords&utm_medium=paid_search&utm_campaign=nonbrand-skincare"
        return "/?utm_source=google&utm_medium=cpc&utm_campaign=nonbrand-skincare"

    if gcamp.campaign_id == "21000000005" and wart_roll < 0.04:
        # W07 double-encoded %2520
        return "/?utm_source=google&utm_medium=cpc&utm_campaign=sb_pmax_allproducts%2520"

    if wart_roll < 0.14:
        # W05 mixed-case keys & values
        return f"/?UTM_Source=Google&UTM_Medium=CPC&utm_campaign={gcamp.name}"
    if wart_roll < 0.28:
        # W09 alias source + W06 + encoding
        encoded = gcamp.utm_campaign_norm.replace("_", "+")
        return f"https://solsticebotanics.example/?utm_source=adwords&utm_medium=paid+search&utm_campaign={encoded}"
    return f"/?utm_source=google&utm_medium=cpc&utm_campaign={gcamp.utm_campaign_norm}"


def _format_created_at(
    d: date,
    rng_ord: np.random.Generator,
    *,
    force_utc_boundary: bool = False,
) -> tuple[str, datetime]:
    """Return ``(formatted_timestamp, local_datetime)`` with DST offsets and ~2% UTC rows."""
    if force_utc_boundary:
        # W04 explicit boundary order: 2026-12-01 03:30:00 +0000 == 2026-11-30 22:30:00 -0500
        utc_dt = datetime(2026, 12, 1, 3, 30, 0, tzinfo=UTC_TZ)
        local_dt = utc_dt.astimezone(REPORTING_TZ)
        return utc_dt.strftime("%Y-%m-%d %H:%M:%S %z"), local_dt

    hour = int(rng_ord.integers(0, 24))
    minute = int(rng_ord.integers(0, 60))
    second = int(rng_ord.integers(0, 60))
    # Avoid ambiguous/non-existent 02:xx hour on DST transition days cleanly.
    if d in (date(2026, 3, 8), date(2026, 11, 1)) and hour == 2:
        hour = 3
    local_dt = datetime(d.year, d.month, d.day, hour, minute, second, tzinfo=REPORTING_TZ)

    # W04: ~2% of rows emitted in UTC +0000 (converted from local America/New_York time).
    if float(rng_ord.random()) < 0.02:
        utc_dt = local_dt.astimezone(UTC_TZ)
        return utc_dt.strftime("%Y-%m-%d %H:%M:%S %z"), local_dt

    return local_dt.strftime("%Y-%m-%d %H:%M:%S %z"), local_dt


def _generate_shopify_csv(
    dates: list[date],
    rng_cust: np.random.Generator,
    rng_ord: np.random.Generator,
) -> str:
    """Generate ``raw/shopify_orders.csv`` using independent customers and orders streams."""
    valid_counts, voided_counts, pending_counts = _daily_order_counts(dates, rng_ord)

    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        [
            "Name",
            "Id",
            "Email",
            "Financial Status",
            "Created at",
            "Currency",
            "Subtotal",
            "Shipping",
            "Taxes",
            "Total",
            "Discount Code",
            "Discount Amount",
            "Refunded Amount",
            "Lineitem quantity",
            "Lineitem name",
            "Lineitem price",
            "Lineitem discount",
            "Lineitem sku",
            "Landing Site",
            "Cancelled at",
            "Billing Name",
            "Shipping Address1",
            "Phone",
        ]
    )

    next_customer_num = 100001
    existing_customers: list[str] = []
    order_seq = 1000
    base_shopify_id = 5100000000000

    for d in dates:
        mk = _month_key(d)
        plan = MONTH_PLAN_BY_KEY[mk]
        sku_weights = _sku_weights_for_day(d)
        n_valid = valid_counts[d]
        n_voided = voided_counts[d]
        n_pending = pending_counts[d]

        # Build orders for day `d` first so daily refund rate is calibrated cleanly
        # (A1/A2: Nov 18 ~31%, Nov 14-17 & 19-22 ~19%, all other days ~4.2% and <20%).
        day_orders: list[dict[str, object]] = []
        statuses = ["valid"] * n_valid + ["voided"] * n_voided + ["pending"] * n_pending
        rng_ord.shuffle(statuses)

        # Reserve the last valid order on 2026-11-30 for the explicit W04 UTC boundary timestamp.
        utc_boundary_idx: int | None = None
        if d == WINDOW_END:
            for idx in range(len(statuses) - 1, -1, -1):
                if statuses[idx] == "valid":
                    utc_boundary_idx = idx
                    break

        for idx, status_kind in enumerate(statuses):
            order_seq += 1
            order_name = f"#SB{order_seq}"
            order_id = str(base_shopify_id + order_seq)

            # Customer assignment via independent customers stream (~0.1% blank email).
            if float(rng_cust.random()) < 0.0012:
                email = ""
            elif not existing_customers or float(rng_cust.random()) < plan.new_customer_share:
                email = f"customer_{next_customer_num:06d}@example.com"
                next_customer_num += 1
                if status_kind == "valid":
                    existing_customers.append(email)
            else:
                pick = int(rng_cust.integers(0, len(existing_customers)))
                email = existing_customers[pick]

            created_str, local_dt = _format_created_at(
                d, rng_ord, force_utc_boundary=(idx == utc_boundary_idx)
            )

            # Basket construction: 1 line (62%), 2 lines (27%), 3 lines (8%), 4 lines (3%).
            # During Nov 14-22 defect window, make ~70% of serum-bearing orders single-line serum.
            in_defect_window = BATCH_DEFECT_START <= d <= BATCH_DEFECT_END
            line_roll = float(rng_ord.random())
            if line_roll < 0.62:
                n_lines = 1
            elif line_roll < 0.89:
                n_lines = 2
            elif line_roll < 0.97:
                n_lines = 3
            else:
                n_lines = 4

            chosen_indices = list(
                rng_ord.choice(len(SKU_CATALOG), size=n_lines, replace=False, p=sku_weights)
            )
            # Collapse ~55% of multi-line serum orders in Nov 14-22 to single-line serum so
            # ~70% of all Nov 14-22 serum orders are single-line (per A1 spec).
            if (
                in_defect_window
                and 0 in chosen_indices
                and n_lines > 1
                and float(rng_ord.random()) < 0.55
            ):
                chosen_indices = [0]

            lines: list[dict[str, object]] = []
            gross_cents = 0
            for sku_idx in chosen_indices:
                spec = SKU_CATALOG[int(sku_idx)]
                q_roll = float(rng_ord.random())
                qty = 1 if q_roll < 0.88 else (2 if q_roll < 0.98 else 3)
                line_gross = spec.price_cents * qty
                gross_cents += line_gross
                lines.append(
                    {
                        "sku": spec.sku,
                        "name": spec.name,
                        "price_cents": spec.price_cents,
                        "qty": qty,
                        "line_gross": line_gross,
                        "line_disc_cents": 0,
                    }
                )

            # Discounts: promo code + occasional line-specific + order-level discount.
            discount_code = ""
            discount_cents = 0
            if plan.promo_code and float(rng_ord.random()) < plan.promo_order_share:
                discount_code = plan.promo_code
                discount_cents = int(round(gross_cents * plan.promo_rate))
                # Split ~30% of discount onto line 0 as line-specific discount for residual math.
                if len(lines) >= 2 and float(rng_ord.random()) < 0.35:
                    max_l0 = min(discount_cents, int(lines[0]["line_gross"]))
                    lines[0]["line_disc_cents"] = int(round(max_l0 * 0.30))
            elif float(rng_ord.random()) < 0.08:
                discount_code = "WELCOME10"
                discount_cents = int(round(gross_cents * 0.10))

            subtotal_cents = gross_cents - discount_cents
            shipping_cents = 0 if subtotal_cents >= 7500 else 695
            taxes_cents = int(round(subtotal_cents * 0.0725))
            total_cents = subtotal_cents + shipping_cents + taxes_cents

            landing_site = _build_landing_site(d, rng_ord)
            has_serum = any(item["sku"] == SERUM_SKU for item in lines)
            is_single_serum = len(lines) == 1 and lines[0]["sku"] == SERUM_SKU

            day_orders.append(
                {
                    "order_name": order_name,
                    "order_id": order_id,
                    "email": email,
                    "status_kind": status_kind,
                    "financial_status": (
                        "voided"
                        if status_kind == "voided"
                        else ("pending" if status_kind == "pending" else "paid")
                    ),
                    "created_str": created_str,
                    "local_dt": local_dt,
                    "subtotal_cents": subtotal_cents,
                    "shipping_cents": shipping_cents,
                    "taxes_cents": taxes_cents,
                    "total_cents": total_cents,
                    "discount_code": discount_code,
                    "discount_cents": discount_cents,
                    "refunded_cents": 0,
                    "cancelled_str": "",
                    "landing_site": landing_site,
                    "lines": lines,
                    "has_serum": has_serum,
                    "is_single_serum": is_single_serum,
                }
            )

        # Assign refunds deterministically for valid orders on day `d`.
        valid_idxs = [i for i, o in enumerate(day_orders) if o["status_kind"] == "valid"]
        day_subtotal = sum(int(day_orders[i]["subtotal_cents"]) for i in valid_idxs)
        if day_subtotal > 0:
            if d == SPIKE_DATE:
                target_rate = 0.315
            elif BATCH_DEFECT_START <= d <= BATCH_DEFECT_END:
                target_rate = 0.190
            else:
                target_rate = 0.0415

            target_refund_cents = int(round(day_subtotal * target_rate))
            # Hard ceiling: non-spike days must never exceed 19.8% (< 20% contract).
            max_day_refund_cents = (
                int(round(day_subtotal * 0.345))
                if d == SPIKE_DATE
                else int(round(day_subtotal * 0.198))
            )

            if BATCH_DEFECT_START <= d <= BATCH_DEFECT_END:
                # Prioritize single-line serum orders (~70%+ of defect refunds), then
                # multi-line serum, plus a small baseline of non-serum orders.
                single_serum = [i for i in valid_idxs if day_orders[i]["is_single_serum"]]
                multi_serum = [
                    i
                    for i in valid_idxs
                    if day_orders[i]["has_serum"] and not day_orders[i]["is_single_serum"]
                ]
                other_orders = [i for i in valid_idxs if not day_orders[i]["has_serum"]]
                rng_ord.shuffle(single_serum)
                rng_ord.shuffle(multi_serum)
                rng_ord.shuffle(other_orders)

                refunded_so_far = 0
                # Baseline ~3.8% on non-serum orders so other SKUs stay near ~4.2%.
                non_serum_sub = sum(int(day_orders[i]["subtotal_cents"]) for i in other_orders)
                non_serum_target = int(round(non_serum_sub * 0.038))
                for oi in other_orders:
                    if refunded_so_far >= non_serum_target:
                        break
                    sub = int(day_orders[oi]["subtotal_cents"])
                    is_full = float(rng_ord.random()) < 0.60
                    ref_amt = sub if is_full else max(100, int(round(sub * 0.55)))
                    if abs(non_serum_target - (refunded_so_far + ref_amt)) > abs(
                        non_serum_target - refunded_so_far
                    ):
                        continue
                    if refunded_so_far + ref_amt <= max_day_refund_cents:
                        day_orders[oi]["refunded_cents"] = ref_amt
                        day_orders[oi]["financial_status"] = (
                            "refunded" if ref_amt == sub else "partially_refunded"
                        )
                        refunded_so_far += ref_amt

                # Fill the remaining batch-defect refund budget from single-line serum first.
                for oi in single_serum + multi_serum:
                    if refunded_so_far >= target_refund_cents:
                        break
                    sub = int(day_orders[oi]["subtotal_cents"])
                    if refunded_so_far + sub > max_day_refund_cents:
                        continue
                    if abs(target_refund_cents - (refunded_so_far + sub)) > abs(
                        target_refund_cents - refunded_so_far
                    ):
                        continue
                    day_orders[oi]["refunded_cents"] = sub
                    day_orders[oi]["financial_status"] = "refunded"
                    # W11: mark ~12% of full refunds with Cancelled at timestamp.
                    if float(rng_ord.random()) < 0.12:
                        cancel_dt = day_orders[oi]["local_dt"] + timedelta(days=2)
                        day_orders[oi]["cancelled_str"] = cancel_dt.strftime("%Y-%m-%d %H:%M:%S %z")
                    refunded_so_far += sub
            else:
                # Normal day baseline (~4.2%), randomly across all SKUs.
                shuffled = list(valid_idxs)
                rng_ord.shuffle(shuffled)
                refunded_so_far = 0
                for oi in shuffled:
                    if refunded_so_far >= target_refund_cents:
                        break
                    sub = int(day_orders[oi]["subtotal_cents"])
                    is_full = float(rng_ord.random()) < 0.55
                    ref_amt = sub if is_full else max(100, int(round(sub * 0.50)))
                    if refunded_so_far + ref_amt > max_day_refund_cents:
                        continue
                    if abs(target_refund_cents - (refunded_so_far + ref_amt)) > abs(
                        target_refund_cents - refunded_so_far
                    ):
                        continue
                    day_orders[oi]["refunded_cents"] = ref_amt
                    day_orders[oi]["financial_status"] = (
                        "refunded" if ref_amt == sub else "partially_refunded"
                    )
                    # W11: ~0.3% of all orders are fully refunded with Cancelled at set.
                    if is_full and float(rng_ord.random()) < 0.16:
                        cancel_dt = day_orders[oi]["local_dt"] + timedelta(days=2)
                        day_orders[oi]["cancelled_str"] = cancel_dt.strftime("%Y-%m-%d %H:%M:%S %z")
                    refunded_so_far += ref_amt

        # Emit CSV rows: order-level financials ONLY on row 1 (W01), blank on rows 2..N.
        for order in day_orders:
            lines = order["lines"]
            assert isinstance(lines, list)
            for line_idx, li in enumerate(lines):
                is_first = line_idx == 0
                writer.writerow(
                    [
                        order["order_name"],
                        order["order_id"],
                        order["email"],
                        order["financial_status"] if is_first else "",
                        order["created_str"] if is_first else "",
                        "USD" if is_first else "",
                        f"{int(order['subtotal_cents']) / 100:.2f}" if is_first else "",
                        f"{int(order['shipping_cents']) / 100:.2f}" if is_first else "",
                        f"{int(order['taxes_cents']) / 100:.2f}" if is_first else "",
                        f"{int(order['total_cents']) / 100:.2f}" if is_first else "",
                        order["discount_code"] if is_first else "",
                        f"{int(order['discount_cents']) / 100:.2f}" if is_first else "",
                        f"{int(order['refunded_cents']) / 100:.2f}" if is_first else "",
                        str(li["qty"]),
                        str(li["name"]),
                        f"{int(li['price_cents']) / 100:.2f}",
                        f"{int(li['line_disc_cents']) / 100:.2f}",
                        str(li["sku"]),
                        order["landing_site"] if is_first else "",
                        order["cancelled_str"] if is_first else "",
                        "REDACTED_NAME",
                        "REDACTED_ADDRESS",
                        "000-000-0000",
                    ]
                )

    return buf.getvalue()


def generate_demo_client(
    workspace: ClientWorkspace,
    seed: int = DEFAULT_DEMO_SEED,
) -> dict[str, str]:
    """Generate the complete deterministic 12-month synthetic demo client under ``workspace``.

    Writes ``brand.yaml``, ``seeds/campaign_utm_map.csv``, ``raw/shopify_orders.csv``,
    ``raw/meta_ads.csv``, and ``raw/google_ads.csv`` using four independent PCG64 streams
    from ``SeedSequence(seed).spawn(4)``. Returns a mapping of relative POSIX path to
    SHA-256 hex digest for all five generated files.
    """
    ss = np.random.SeedSequence(seed)
    s_cust, s_ord, s_meta, s_goog = ss.spawn(4)
    rng_cust = np.random.Generator(np.random.PCG64(s_cust))
    rng_ord = np.random.Generator(np.random.PCG64(s_ord))
    rng_meta = np.random.Generator(np.random.PCG64(s_meta))
    rng_goog = np.random.Generator(np.random.PCG64(s_goog))

    dates = _all_window_dates()

    brand_text = _render_brand_yaml(workspace.client_slug)
    utm_text = _render_campaign_utm_map_csv()
    shopify_text = _generate_shopify_csv(dates, rng_cust, rng_ord)
    meta_text = _generate_meta_csv(dates, rng_meta)
    google_text = _generate_google_csv(dates, rng_goog)

    checksums: dict[str, str] = {}
    checksums["brand.yaml"] = _write_text_and_sha256(workspace.brand_yaml, brand_text)
    checksums["seeds/campaign_utm_map.csv"] = _write_text_and_sha256(
        workspace.campaign_utm_map_csv, utm_text
    )
    checksums["raw/shopify_orders.csv"] = _write_text_and_sha256(
        workspace.shopify_orders_csv, shopify_text
    )
    checksums["raw/meta_ads.csv"] = _write_text_and_sha256(workspace.meta_ads_csv, meta_text)
    # W17: Google Ads CSV carries a UTF-8 BOM.
    checksums["raw/google_ads.csv"] = _write_text_and_sha256(
        workspace.google_ads_csv, google_text, encoding="utf-8-sig"
    )
    return checksums
