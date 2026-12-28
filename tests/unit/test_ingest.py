"""Unit tests for the pre-dbt ingest layer and all seven EXO-ING-* error codes."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from exodus.config import ClientWorkspace, WorkspaceSecurityError, load_brand_config
from exodus.demo import generate_demo_client
from exodus.ingest import (
    EXO_ING_CURRENCY,
    EXO_ING_ENCODING,
    EXO_ING_GOOGLE_HEADER,
    EXO_ING_LOCALE,
    EXO_ING_META_CURRENCY,
    EXO_ING_META_RANGE,
    EXO_ING_MISSING_COLUMN,
    IngestError,
    hash_customer_email,
    ingest_campaign_utm_map,
    ingest_client,
    ingest_google_ads,
    ingest_meta_ads,
    ingest_shopify_orders,
    load_ingest_manifest,
)


def _setup_minimal_client(tmp_path: Path, slug: str = "demo") -> ClientWorkspace:
    ws = ClientWorkspace(slug, clients_root=tmp_path)
    generate_demo_client(ws)
    return ws


def test_ingest_demo_client_lands_canonical_parquet_and_manifest(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    manifest = ingest_client(
        ws,
        brand=brand,
        env={"SOURCE_DATE_EPOCH": "1796133600", "EXODUS_CUSTOMER_SALT": "unit-salt"},
    )

    assert manifest.schema_version == "1.0.0"
    assert manifest.client_slug == "demo"
    assert manifest.ingested_at == "2026-12-01T14:00:00Z"
    assert manifest.brand_currency == "USD"
    assert manifest.warnings == []

    # Round-trip manifest reload.
    reloaded = load_ingest_manifest(ws.manifest_path)
    assert reloaded == manifest

    # Verify exact Parquet schemas and types for all 4 sources.
    expected_schemas = {
        "shopify_orders.parquet": [
            "_source_row_num",
            "order_name",
            "order_id",
            "customer_key",
            "financial_status",
            "created_at_raw",
            "order_currency",
            "subtotal",
            "shipping",
            "taxes",
            "total",
            "discount_code",
            "discount_amount",
            "refunded_amount",
            "lineitem_quantity",
            "lineitem_name",
            "lineitem_price",
            "lineitem_discount",
            "lineitem_sku",
            "landing_site_raw",
            "cancelled_at_raw",
            "_source_file_sha256",
            "_ingested_at",
        ],
        "meta_ads.parquet": [
            "_source_row_num",
            "reporting_starts",
            "reporting_ends",
            "campaign_name",
            "campaign_id",
            "attribution_setting",
            "amount_spent_raw",
            "account_currency",
            "impressions",
            "reach",
            "link_clicks",
            "purchases",
            "purchase_conversion_value",
            "_source_file_sha256",
            "_ingested_at",
        ],
        "google_ads.parquet": [
            "_source_row_num",
            "day",
            "campaign_id",
            "campaign_name",
            "campaign_type",
            "currency_code",
            "cost",
            "impressions",
            "clicks",
            "conversions",
            "conv_value",
            "_source_file_sha256",
            "_ingested_at",
        ],
        "campaign_utm_map.parquet": [
            "_source_row_num",
            "channel",
            "platform_campaign_id",
            "platform_campaign_name",
            "utm_source_norm",
            "utm_medium_norm",
            "utm_campaign_norm",
            "segment",
            "notes",
            "_source_file_sha256",
            "_ingested_at",
        ],
    }
    for filename, expected_cols in expected_schemas.items():
        table = pq.read_table(ws.parquet_raw_dir / filename)
        assert table.schema.names == expected_cols
        assert table.schema.field("_source_row_num").type == pa.int64()
        for col in expected_cols[1:]:
            assert table.schema.field(col).type == pa.string()

    # Verify PII stripping on Shopify Parquet.
    shopify_table = pq.read_table(ws.parquet_raw_dir / "shopify_orders.parquet")
    assert manifest.sources.shopify_orders.dropped_columns == [
        "Billing Name",
        "Shipping Address1",
        "Phone",
    ]
    assert "Email" not in shopify_table.schema.names
    assert "Billing Name" not in shopify_table.schema.names
    cust_keys = [k for k in shopify_table["customer_key"].to_pylist() if k is not None]
    assert len(cust_keys) > 0
    assert all(len(k) == 64 and "@" not in k for k in cust_keys)
    # Blank emails become NULL customer_key.
    assert any(k is None for k in shopify_table["customer_key"].to_pylist())

    # Verify Meta summary row filter and dynamic currency detection.
    assert manifest.sources.meta_ads.detected_currency == "USD"
    assert manifest.sources.meta_ads.rows_filtered.summary == 1
    assert manifest.sources.meta_ads.dropped_columns == ["Purchase ROAS (return on ad spend)"]
    meta_table = pq.read_table(ws.parquet_raw_dir / "meta_ads.parquet")
    assert meta_table.num_rows == manifest.sources.meta_ads.rows_emitted
    assert any(v == "--" for v in meta_table["impressions"].to_pylist())

    # Verify Google BOM, 2-line preamble, and 2 Total: summary rows filtered.
    assert manifest.sources.google_ads.encoding == "utf-8-sig"
    assert manifest.sources.google_ads.header_row_index == 2
    assert manifest.sources.google_ads.report_title == "Campaign performance report"
    assert manifest.sources.google_ads.preamble_date_range is not None
    assert manifest.sources.google_ads.preamble_date_range.start == "2025-12-01"
    assert manifest.sources.google_ads.preamble_date_range.end == "2026-11-30"
    assert manifest.sources.google_ads.rows_filtered.summary == 2
    assert manifest.sources.google_ads.dropped_columns == ["CTR", "Conv. rate"]

    # Verify UTM map count.
    assert manifest.sources.campaign_utm_map.rows_emitted == 10


def test_hash_customer_email_salted_and_blank() -> None:
    expected = hashlib.sha256(b"salt123alice@example.com").hexdigest()
    assert hash_customer_email("  Alice@Example.com ", salt="salt123") == expected
    assert hash_customer_email("   ", salt="salt123") is None
    assert hash_customer_email(None, salt="salt123") is None


def test_shopify_order_id_fallback_when_id_column_absent(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.shopify_orders_csv.write_text(
        "Name,Email,Financial Status,Created at,Currency,Subtotal,Shipping,Taxes,Total,"
        "Discount Code,Discount Amount,Refunded Amount,Lineitem quantity,Lineitem name,"
        "Lineitem price,Lineitem discount,Lineitem sku,Landing Site,Cancelled at\n"
        "#SB1001,customer_100001@example.com,paid,2026-11-01 10:00:00 -0400,USD,48.00,"
        "6.95,3.48,58.43,,0.00,0.00,1,Vitamin C Glow Serum,48.00,0.00,SB-SERUM-01,,\n",
        encoding="utf-8",
    )
    ws.ensure_runtime_dirs()
    m, _ = ingest_shopify_orders(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert m.order_id_fallback is True
    tbl = pq.read_table(ws.parquet_raw_dir / "shopify_orders.parquet")
    assert tbl["order_id"].to_pylist() == ["#SB1001"]


def test_google_utf16le_tsv_export_supported(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    tsv_text = (
        "Campaign performance report\n"
        '"November 1, 2026 - November 30, 2026"\n'
        "Day\tCampaign ID\tCampaign\tCampaign type\tCurrency code\tCost\tImpressions\t"
        "Clicks\tCTR\tConversions\tConv. value\tConv. rate\n"
        '2026-11-01\t21000000001\tSB_Brand_Search_Exact\tSearch\tUSD\t"$120.00"\t'
        '"1,000"\t90\t9.00%\t12.00\t"$1,100.00"\t13.33%\n'
        'Total: Account\t--\t--\t--\tUSD\t"$120.00"\t"1,000"\t'
        '90\t9.00%\t12.00\t"$1,100.00"\t13.33%\n'
    )
    ws.google_ads_csv.write_bytes(tsv_text.encode("utf-16"))
    ws.ensure_runtime_dirs()
    m, _ = ingest_google_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert m.encoding == "utf-16-le"
    assert m.header_row_index == 2
    assert m.rows_filtered.summary == 1
    assert m.rows_emitted == 1


def test_meta_unexpected_attribution_setting_emits_warning(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.meta_ads_csv.write_text(
        "Reporting starts,Reporting ends,Campaign name,Campaign ID,Attribution setting,"
        "Amount spent (USD),Impressions,Reach,Link clicks,Purchases,Purchase conversion value\n"
        "2026-11-01,2026-11-01,SB - Test,120210000000000101,1-day click,"
        "100.00,1000,800,15,5.00,400.00\n",
        encoding="utf-8",
    )
    ws.ensure_runtime_dirs()
    m, warnings = ingest_meta_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert m.attribution_settings == ["1-day click"]
    assert len(warnings) == 1
    assert "1-day click" in warnings[0]


# ------------------------------------------------------------------ 7 EXO-ING-* error codes


def test_error_exo_ing_encoding(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.ensure_runtime_dirs()

    # Invalid Latin-1 byte sequence on Shopify.
    ws.shopify_orders_csv.write_bytes(b"Name,Email\n#SB1,\xff\xfeinvalid\n")
    with pytest.raises(IngestError) as exc_info:
        ingest_shopify_orders(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_ENCODING

    # UTF-16LE is rejected on Meta Ads (only permitted for Google Ads TSV).
    ws.meta_ads_csv.write_bytes("Reporting starts,Campaign ID\n".encode("utf-16"))
    with pytest.raises(IngestError) as exc_info:
        ingest_meta_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_ENCODING


def test_error_exo_ing_locale(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.ensure_runtime_dirs()

    # European comma-decimal in Shopify.
    ws.shopify_orders_csv.write_text(
        "Name,Id,Email,Financial Status,Created at,Currency,Subtotal,Shipping,Taxes,Total,"
        "Discount Code,Discount Amount,Refunded Amount,Lineitem quantity,Lineitem name,"
        "Lineitem price,Lineitem discount,Lineitem sku,Landing Site,Cancelled at\n"
        '#SB1,1,a@example.com,paid,2026-11-01 10:00:00 -0400,USD,"1.234,56",0.00,0.00,'
        '"1.234,56",,0.00,0.00,1,Serum,"1.234,56",0.00,SB-SERUM-01,,\n',
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_shopify_orders(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_LOCALE

    # European comma-decimal in Google Ads.
    ws.google_ads_csv.write_text(
        "Campaign performance report\n"
        '"November 1, 2026 - November 30, 2026"\n'
        "Day,Campaign ID,Campaign,Campaign type,Currency code,"
        "Cost,Impressions,Clicks,Conversions,Conv. value\n"
        "2026-11-01,21000000001,SB_Brand_Search_Exact,Search,USD,"
        '"$1.234,56",1000,50,5.00,"$4.000,00"\n',
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_google_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_LOCALE


def test_error_exo_ing_missing_column(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.ensure_runtime_dirs()

    ws.shopify_orders_csv.write_text("Name,Email\n#SB1,a@example.com\n", encoding="utf-8")
    with pytest.raises(IngestError) as exc_info:
        ingest_shopify_orders(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_MISSING_COLUMN
    assert "Subtotal" in str(exc_info.value)

    ws.campaign_utm_map_csv.write_text("channel,platform_campaign_id\nmeta,1\n", encoding="utf-8")
    with pytest.raises(IngestError) as exc_info:
        ingest_campaign_utm_map(ws, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_MISSING_COLUMN


def test_error_exo_ing_meta_currency(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.ensure_runtime_dirs()

    # Zero Amount spent headers.
    ws.meta_ads_csv.write_text(
        "Reporting starts,Reporting ends,Campaign name,Campaign ID,"
        "Impressions,Link clicks,Purchases,Purchase conversion value\n"
        "2026-11-01,2026-11-01,C,1,100,10,1,50\n",
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_meta_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_META_CURRENCY

    # Multiple Amount spent headers.
    ws.meta_ads_csv.write_text(
        "Reporting starts,Reporting ends,Campaign name,Campaign ID,"
        "Amount spent (USD),Amount spent (EUR),"
        "Impressions,Link clicks,Purchases,Purchase conversion value\n"
        "2026-11-01,2026-11-01,C,1,10,9,100,10,1,50\n",
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_meta_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_META_CURRENCY

    # Mismatched currency EUR vs brand USD.
    ws.meta_ads_csv.write_text(
        "Reporting starts,Reporting ends,Campaign name,Campaign ID,Amount spent (EUR),"
        "Impressions,Link clicks,Purchases,Purchase conversion value\n"
        "2026-11-01,2026-11-01,C,1,10.00,100,10,1,50.00\n",
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_meta_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_META_CURRENCY


def test_error_exo_ing_meta_range(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.ensure_runtime_dirs()

    ws.meta_ads_csv.write_text(
        "Reporting starts,Reporting ends,Campaign name,Campaign ID,Amount spent (USD),"
        "Impressions,Link clicks,Purchases,Purchase conversion value\n"
        "2026-11-01,2026-11-07,Weekly Rollup,120210000000000101,700.00,10000,150,20.00,1500.00\n",
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_meta_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_META_RANGE


def test_error_exo_ing_google_header(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.ensure_runtime_dirs()

    preamble = "\n".join(f"Preamble line {i}" for i in range(25))
    ws.google_ads_csv.write_text(
        f"{preamble}\nDay,Campaign ID,Campaign,Campaign type,"
        "Cost,Impressions,Clicks,Conversions,Conv. value\n",
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_google_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_GOOGLE_HEADER


def test_error_exo_ing_currency(tmp_path: Path) -> None:
    ws = _setup_minimal_client(tmp_path)
    brand = load_brand_config(ws)
    ws.ensure_runtime_dirs()

    # Shopify currency mismatch.
    ws.shopify_orders_csv.write_text(
        "Name,Id,Email,Financial Status,Created at,Currency,Subtotal,Shipping,Taxes,Total,"
        "Discount Code,Discount Amount,Refunded Amount,Lineitem quantity,Lineitem name,"
        "Lineitem price,Lineitem discount,Lineitem sku,Landing Site,Cancelled at\n"
        "#SB1,1,a@example.com,paid,2026-11-01 10:00:00 -0400,EUR,48.00,0.00,0.00,48.00,"
        ",0.00,0.00,1,Serum,48.00,0.00,SB-SERUM-01,,\n",
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_shopify_orders(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_CURRENCY

    # Google currency mismatch.
    ws.google_ads_csv.write_text(
        "Campaign performance report\n"
        '"November 1, 2026 - November 30, 2026"\n'
        "Day,Campaign ID,Campaign,Campaign type,Currency code,"
        "Cost,Impressions,Clicks,Conversions,Conv. value\n"
        "2026-11-01,21000000001,SB_Brand_Search_Exact,Search,EUR,"
        '"$100.00",1000,50,5.00,"$400.00"\n',
        encoding="utf-8",
    )
    with pytest.raises(IngestError) as exc_info:
        ingest_google_ads(ws, brand, ingested_at="2026-12-01T00:00:00Z")
    assert exc_info.value.code == EXO_ING_CURRENCY


def test_ingest_client_enforces_git_boundary_for_non_demo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    ws = ClientWorkspace("acme", clients_root=repo / "clients")
    generate_demo_client(ws)
    with pytest.raises(WorkspaceSecurityError):
        ingest_client(ws)
