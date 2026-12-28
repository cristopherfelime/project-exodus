"""Unit tests for the deterministic 12-month synthetic demo generator."""

from __future__ import annotations

import csv
import io
import math
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from exodus.config import ClientWorkspace, load_brand_config
from exodus.demo import DEFAULT_DEMO_SEED, generate_demo_client
from exodus.demo.generator import MONTH_PLANS

REPORTING_TZ = ZoneInfo("America/New_York")
VALID_STATUSES = {"paid", "partially_paid", "partially_refunded", "refunded"}


def _parse_money(text: str) -> Decimal:
    cleaned = text.strip().replace("$", "").replace(",", "")
    return Decimal(cleaned) if cleaned and cleaned not in {"--", "-"} else Decimal("0")


def test_generator_is_byte_deterministic_and_uses_lf_and_bom(tmp_path: Path) -> None:
    ws1 = ClientWorkspace("demo", clients_root=tmp_path / "run1")
    ws2 = ClientWorkspace("demo", clients_root=tmp_path / "run2")

    hashes1 = generate_demo_client(ws1, seed=DEFAULT_DEMO_SEED)
    hashes2 = generate_demo_client(ws2, seed=DEFAULT_DEMO_SEED)

    assert set(hashes1.keys()) == {
        "brand.yaml",
        "seeds/campaign_utm_map.csv",
        "raw/shopify_orders.csv",
        "raw/meta_ads.csv",
        "raw/google_ads.csv",
    }
    assert hashes1 == hashes2

    # Generated brand.yaml must pass strict BrandConfig validation.
    brand = load_brand_config(ws1)
    assert brand.client_slug == "demo"
    assert brand.client.display_name == "Solstice Botanics"
    assert brand.agency.display_name == "Northstar Growth Studio"

    # Every file uses LF endings (no CRLF) and Google Ads starts with a UTF-8 BOM (W17).
    for rel in hashes1:
        raw = ws1.path(*rel.split("/")).read_bytes()
        assert b"\r\n" not in raw, f"CRLF detected in {rel}"
    assert ws1.google_ads_csv.read_bytes().startswith(b"\xef\xbb\xbf")


def test_generator_warts_accounting_and_calibration_bands(tmp_path: Path) -> None:
    ws = ClientWorkspace("demo", clients_root=tmp_path)
    generate_demo_client(ws, seed=DEFAULT_DEMO_SEED)

    # ----------------------------------------------------------------- campaign_utm_map.csv
    with ws.campaign_utm_map_csv.open(encoding="utf-8", newline="") as fh:
        utm_rows = list(csv.DictReader(fh))
    assert len(utm_rows) == 10
    w20_rows = [r for r in utm_rows if r["platform_campaign_id"] == "21000000003"]
    assert len(w20_rows) == 1
    assert w20_rows[0]["utm_campaign_norm"] == "nonbrand_skincare"
    assert w20_rows[0]["segment"] == "Non-Brand"

    # ----------------------------------------------------------------- raw/meta_ads.csv
    with ws.meta_ads_csv.open(encoding="utf-8", newline="") as fh:
        meta_reader = csv.reader(fh)
        meta_header = next(meta_reader)
        meta_rows = list(meta_reader)

    # W12 & W14: dynamic currency header, extra ROAS column, 1 trailing summary row.
    assert "Amount spent (USD)" in meta_header
    assert "Purchase ROAS (return on ad spend)" in meta_header
    idx_m_start = meta_header.index("Reporting starts")
    idx_m_end = meta_header.index("Reporting ends")
    idx_m_cid = meta_header.index("Campaign ID")
    idx_m_attr = meta_header.index("Attribution setting")
    idx_m_spend = meta_header.index("Amount spent (USD)")
    idx_m_impr = meta_header.index("Impressions")
    idx_m_rev = meta_header.index("Purchase conversion value")

    summary_meta = [r for r in meta_rows if not r[idx_m_cid].strip()]
    assert len(summary_meta) == 1
    assert meta_rows[-1] == summary_meta[0]

    data_meta = [r for r in meta_rows if r[idx_m_cid].strip()]
    meta_sentinel_rows = 0
    meta_daily_spend: dict[date, Decimal] = defaultdict(Decimal)
    meta_monthly_spend: dict[str, Decimal] = defaultdict(Decimal)
    meta_monthly_rev: dict[str, Decimal] = defaultdict(Decimal)

    for r in data_meta:
        assert r[idx_m_start] == r[idx_m_end]
        assert r[idx_m_attr] == "7-day click or 1-day view"
        d = date.fromisoformat(r[idx_m_start])
        spend = _parse_money(r[idx_m_spend])
        rev = _parse_money(r[idx_m_rev])
        if r[idx_m_impr] == "--":
            meta_sentinel_rows += 1
        meta_daily_spend[d] += spend
        meta_monthly_spend[r[idx_m_start][:7]] += spend
        meta_monthly_rev[r[idx_m_start][:7]] += rev

    # W13: ~2% sentinel rows.
    assert 0.005 <= meta_sentinel_rows / len(data_meta) <= 0.06

    # ----------------------------------------------------------------- raw/google_ads.csv
    google_text = ws.google_ads_csv.read_text(encoding="utf-8-sig")
    google_lines = google_text.splitlines()
    # W16: 2-line preamble before header on line 2.
    assert google_lines[0] == "Campaign performance report"
    assert google_lines[1] == '"December 1, 2025 - November 30, 2026"'
    assert google_lines[2].startswith("Day,Campaign ID,Campaign,Campaign type,Currency code,")

    g_reader = csv.DictReader(io.StringIO("\n".join(google_lines[2:])))
    google_rows = list(g_reader)
    g_totals = [r for r in google_rows if r["Day"].startswith("Total:")]
    # W19: 2 trailing Total rows.
    assert [r["Day"] for r in g_totals] == ["Total: Campaigns", "Total: Account"]

    google_data = [r for r in google_rows if not r["Day"].startswith("Total:")]
    # W18: formatted strings ($ / , / %).
    assert google_data[0]["Cost"].startswith("$")
    assert google_data[0]["CTR"].endswith("%")

    google_daily_spend: dict[date, Decimal] = defaultdict(Decimal)
    google_monthly_spend: dict[str, Decimal] = defaultdict(Decimal)
    google_monthly_rev: dict[str, Decimal] = defaultdict(Decimal)
    for r in google_data:
        d = date.fromisoformat(r["Day"])
        cost = _parse_money(r["Cost"])
        rev = _parse_money(r["Conv. value"])
        google_daily_spend[d] += cost
        google_monthly_spend[r["Day"][:7]] += cost
        google_monthly_rev[r["Day"][:7]] += rev

    # Verify daily spend smoothness across all 365 days for BOTH channels (DQ-13 & DQ-14)
    # and strictly < +40% DoD on 2026-11-20..2026-11-27.
    for channel_name, daily_map in (("meta", meta_daily_spend), ("google", google_daily_spend)):
        ordered_days = sorted(daily_map.keys())
        assert len(ordered_days) == 365
        spends = [float(daily_map[d]) for d in ordered_days]
        for i in range(1, len(spends)):
            dod = abs(spends[i] - spends[i - 1]) / spends[i - 1]
            assert dod < 0.50, f"{channel_name} DoD swing {dod:.3f} on {ordered_days[i]}"
            if date(2026, 11, 20) <= ordered_days[i] <= date(2026, 11, 27):
                assert dod < 0.40, f"{channel_name} BFCM DoD {dod:.3f} on {ordered_days[i]}"
            if i >= 3:
                window = spends[max(0, i - 28) : i]
                mean = sum(window) / len(window)
                var = sum((x - mean) ** 2 for x in window) / (len(window) - 1)
                std = math.sqrt(var)
                if std > 0:
                    z = abs(spends[i] - mean) / std
                    assert z < 3.0, f"{channel_name} z-score {z:.2f} on {ordered_days[i]}"

    # ----------------------------------------------------------------- raw/shopify_orders.csv
    with ws.shopify_orders_csv.open(encoding="utf-8", newline="") as fh:
        s_reader = csv.DictReader(fh)
        assert s_reader.fieldnames is not None
        # W10: extra PII columns present in raw CSV with synthetic tokens.
        for extra_pii in ("Billing Name", "Shipping Address1", "Phone"):
            assert extra_pii in s_reader.fieldnames

        orders: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in s_reader:
            orders[row["Id"]].append(row)

    multi_line_orders = 0
    voided_orders = 0
    pending_orders = 0
    cancelled_full_refunds = 0
    tz_offsets: set[str] = set()
    has_explicit_utc_boundary = False
    has_mixed_case_utm = False
    has_encoded_utm = False
    has_double_encoded_utm = False
    has_alias_utm = False
    has_w20_utm = False
    has_w15_utm = False
    has_unmapped_utm = False
    no_query_orders = 0

    monthly_valid_orders: dict[str, int] = defaultdict(int)
    monthly_subtotal: dict[str, Decimal] = defaultdict(Decimal)
    monthly_refunded: dict[str, Decimal] = defaultdict(Decimal)
    daily_subtotal: dict[date, Decimal] = defaultdict(Decimal)
    daily_refunded: dict[date, Decimal] = defaultdict(Decimal)
    nov_sku_net: dict[str, Decimal] = defaultdict(Decimal)
    nov_sku_ref: dict[str, Decimal] = defaultdict(Decimal)
    nov_defect_serum_refunded_total = 0
    nov_defect_serum_refunded_single = 0
    nov_unmapped_net = Decimal("0")

    for oid, rows in orders.items():
        first = rows[0]
        if len(rows) > 1:
            multi_line_orders += 1
            # W01: order-level fields blank on lines 2..N.
            for later in rows[1:]:
                for field in (
                    "Financial Status",
                    "Created at",
                    "Subtotal",
                    "Shipping",
                    "Taxes",
                    "Total",
                    "Discount Amount",
                    "Refunded Amount",
                    "Landing Site",
                ):
                    assert later[field] == "", f"Order {oid} populated {field} on non-first row"

        # Exact Shopify accounting to the cent.
        line_gross_sum = sum(
            Decimal(r["Lineitem price"]) * int(r["Lineitem quantity"]) for r in rows
        )
        subtotal = Decimal(first["Subtotal"])
        shipping = Decimal(first["Shipping"])
        taxes = Decimal(first["Taxes"])
        total = Decimal(first["Total"])
        discount = Decimal(first["Discount Amount"])
        refunded = Decimal(first["Refunded Amount"])

        assert subtotal == line_gross_sum - discount
        assert total == subtotal + shipping + taxes
        assert Decimal("0") <= refunded <= subtotal

        # Synthetic email domain & placeholder PII checks.
        if first["Email"]:
            assert first["Email"].endswith("@example.com")
        assert first["Billing Name"] == "REDACTED_NAME"

        # Timestamps & W04 offsets.
        created = first["Created at"]
        tz_offsets.add(created.rsplit(" ", 1)[-1])
        if created == "2026-12-01 03:30:00 +0000":
            has_explicit_utc_boundary = True
        local_dt = datetime.strptime(created, "%Y-%m-%d %H:%M:%S %z").astimezone(REPORTING_TZ)
        local_day = local_dt.date()
        local_month = local_dt.strftime("%Y-%m")
        assert date(2025, 12, 1) <= local_day <= date(2026, 11, 30)

        # Landing site wart checks.
        ls = first["Landing Site"]
        if not ls or "?" not in ls:
            no_query_orders += 1
        else:
            if "UTM_Source=" in ls:
                has_mixed_case_utm = True
            if "%20" in ls or "+" in ls or "%7C" in ls:
                has_encoded_utm = True
            if "%2520" in ls:
                has_double_encoded_utm = True
            if any(tok in ls for tok in ("utm_source=fb", "utm_source=ig", "utm_source=adwords")):
                has_alias_utm = True
            if "utm_campaign=nonbrand-skincare" in ls:
                has_w20_utm = True
            if "BFCM%20Serum%20Launch" in ls or "Holiday+2025+%7C+Gift+Kits" in ls:
                has_w15_utm = True
            if "test_creative_v2" in ls:
                has_unmapped_utm = True

        fs = first["Financial Status"]
        if fs == "voided":
            voided_orders += 1
            continue
        if fs == "pending":
            pending_orders += 1
            continue
        assert fs in VALID_STATUSES
        if fs == "refunded" and first["Cancelled at"]:
            cancelled_full_refunds += 1

        monthly_valid_orders[local_month] += 1
        monthly_subtotal[local_month] += subtotal
        monthly_refunded[local_month] += refunded
        daily_subtotal[local_day] += subtotal
        daily_refunded[local_day] += refunded

        if local_month == "2026-11":
            if "test_creative_v2" in ls or "utm_source=klaviyo" in ls:
                nov_unmapped_net += subtotal - refunded

            # Allocate discounts and refunds proportionally just like stg_shopify_order_items.
            line_specific = [Decimal(r["Lineitem discount"]) for r in rows]
            residual_disc = discount - sum(line_specific)
            weights = [
                Decimal(r["Lineitem price"]) * int(r["Lineitem quantity"]) - line_specific[i]
                for i, r in enumerate(rows)
            ]
            w_sum = sum(weights)
            line_nets: list[Decimal] = []
            alloc_d_so_far = Decimal("0")
            for i, w in enumerate(weights):
                if i < len(weights) - 1:
                    ad = (residual_disc * w / w_sum).quantize(Decimal("0.01"))
                    alloc_d_so_far += ad
                else:
                    ad = residual_disc - alloc_d_so_far
                line_nets.append(weights[i] - ad)
            net_sum = sum(line_nets)
            alloc_r_so_far = Decimal("0")
            for i, ln in enumerate(line_nets):
                if i < len(line_nets) - 1:
                    ar = (refunded * ln / net_sum).quantize(Decimal("0.01"))
                    alloc_r_so_far += ar
                else:
                    ar = refunded - alloc_r_so_far
                sku = rows[i]["Lineitem sku"]
                nov_sku_net[sku] += ln
                nov_sku_ref[sku] += ar

            if (
                date(2026, 11, 14) <= local_day <= date(2026, 11, 22)
                and refunded > 0
                and any(r["Lineitem sku"] == "SB-SERUM-01" for r in rows)
            ):
                nov_defect_serum_refunded_total += 1
                if len(rows) == 1 and rows[0]["Lineitem sku"] == "SB-SERUM-01":
                    nov_defect_serum_refunded_single += 1

    # Verify warts presence.
    assert 0.32 <= multi_line_orders / len(orders) <= 0.44
    assert voided_orders > 100
    assert pending_orders > 50
    assert cancelled_full_refunds > 20
    assert {"-0500", "-0400", "+0000"}.issubset(tz_offsets)
    assert has_explicit_utc_boundary
    assert has_mixed_case_utm
    assert has_encoded_utm
    assert has_double_encoded_utm
    assert has_alias_utm
    assert has_w20_utm
    assert has_w15_utm
    assert has_unmapped_utm
    assert 0.18 <= no_query_orders / len(orders) <= 0.26

    # Verify Sec 2.4 monthly orders (+-5%), total ad spend (+-3%), and Overlap Ratio bands.
    for plan in MONTH_PLANS:
        mk = plan.month
        obs_orders = monthly_valid_orders[mk]
        assert abs(obs_orders - plan.valid_orders) / plan.valid_orders <= 0.05, mk

        obs_spend = float(meta_monthly_spend[mk] + google_monthly_spend[mk])
        assert abs(obs_spend - plan.total_ad_spend) / plan.total_ad_spend <= 0.03, mk

        net_sales = float(monthly_subtotal[mk] - monthly_refunded[mk])
        platform_rev = float(meta_monthly_rev[mk] + google_monthly_rev[mk])
        overlap = platform_rev / net_sales
        if mk == "2026-11":
            assert 1.58 <= overlap <= 1.66, f"2026-11 overlap={overlap:.4f}"
        elif mk == "2026-10":
            assert 1.28 <= overlap <= 1.34, f"2026-10 overlap={overlap:.4f}"
        elif mk == "2025-12":
            assert 1.30 <= overlap <= 1.45, f"2025-12 overlap={overlap:.4f}"
        else:
            assert 1.20 <= overlap <= 1.40, f"{mk} overlap={overlap:.4f}"

    # Verify A1: 2026-11 store cohort refund rate, 2026-10 baseline, and SB-SERUM-01 spike.
    oct_ref_rate = float(monthly_refunded["2026-10"] / monthly_subtotal["2026-10"])
    nov_ref_rate = float(monthly_refunded["2026-11"] / monthly_subtotal["2026-11"])
    serum_ref_rate = float(nov_sku_ref["SB-SERUM-01"] / nov_sku_net["SB-SERUM-01"])
    assert 0.036 <= oct_ref_rate <= 0.048
    assert 0.094 <= nov_ref_rate <= 0.102
    assert 0.20 <= serum_ref_rate <= 0.25
    assert nov_defect_serum_refunded_single / nov_defect_serum_refunded_total >= 0.60

    # Verify A2: 2026-11-18 daily cohort refund rate in [0.27, 0.35], no other day > 0.20.
    for d, sub in daily_subtotal.items():
        rate = float(daily_refunded[d] / sub)
        if d == date(2026, 11, 18):
            assert 0.27 <= rate <= 0.35, f"2026-11-18 daily refund rate={rate:.4f}"
        else:
            assert rate <= 0.20, f"Unexpected daily refund spike {rate:.4f} on {d}"

    # Verify A4: Blended MER compression in 2026-11 vs 2026-10.
    oct_net = float(monthly_subtotal["2026-10"] - monthly_refunded["2026-10"])
    oct_spend = float(meta_monthly_spend["2026-10"] + google_monthly_spend["2026-10"])
    nov_net = float(monthly_subtotal["2026-11"] - monthly_refunded["2026-11"])
    nov_spend = float(meta_monthly_spend["2026-11"] + google_monthly_spend["2026-11"])
    assert oct_net / oct_spend >= 3.00
    assert 2.55 <= nov_net / nov_spend <= 2.88

    # Verify W21: unmapped revenue share in 2026-11 strictly below 15%.
    assert 0.03 <= float(nov_unmapped_net) / nov_net < 0.15
