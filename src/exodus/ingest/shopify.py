"""Pre-dbt ingest for Shopify Orders CSV (``raw/shopify_orders.csv``)."""

from __future__ import annotations

import csv
import hashlib
import io
import os
from collections.abc import Mapping

import pyarrow as pa

from exodus.config.brand import BrandConfig
from exodus.config.workspace import ClientWorkspace
from exodus.ingest.errors import (
    EXO_ING_CURRENCY,
    EXO_ING_MISSING_COLUMN,
    IngestError,
    cell_or_none,
    check_money_locale,
    decode_csv_bytes,
    is_blank_row,
    sha256_bytes,
    write_parquet_atomic,
)
from exodus.ingest.manifest import RowsFiltered, ShopifySourceManifest

SOURCE_NAME = "shopify_orders"

REQUIRED_HEADERS: tuple[str, ...] = (
    "Name",
    "Email",
    "Financial Status",
    "Created at",
    "Subtotal",
    "Shipping",
    "Taxes",
    "Total",
    "Discount Amount",
    "Refunded Amount",
    "Lineitem quantity",
    "Lineitem name",
    "Lineitem price",
    "Lineitem sku",
)

OPTIONAL_HEADERS: tuple[str, ...] = (
    "Id",
    "Currency",
    "Discount Code",
    "Lineitem discount",
    "Landing Site",
    "Cancelled at",
)

ALLOWLISTED_HEADERS: frozenset[str] = frozenset(REQUIRED_HEADERS) | frozenset(OPTIONAL_HEADERS)

MONEY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("Subtotal", "subtotal"),
    ("Shipping", "shipping"),
    ("Taxes", "taxes"),
    ("Total", "total"),
    ("Discount Amount", "discount_amount"),
    ("Refunded Amount", "refunded_amount"),
    ("Lineitem price", "lineitem_price"),
    ("Lineitem discount", "lineitem_discount"),
)

SHOPIFY_PARQUET_SCHEMA = pa.schema(
    [
        ("_source_row_num", pa.int64()),
        ("order_name", pa.string()),
        ("order_id", pa.string()),
        ("customer_key", pa.string()),
        ("financial_status", pa.string()),
        ("created_at_raw", pa.string()),
        ("order_currency", pa.string()),
        ("subtotal", pa.string()),
        ("shipping", pa.string()),
        ("taxes", pa.string()),
        ("total", pa.string()),
        ("discount_code", pa.string()),
        ("discount_amount", pa.string()),
        ("refunded_amount", pa.string()),
        ("lineitem_quantity", pa.string()),
        ("lineitem_name", pa.string()),
        ("lineitem_price", pa.string()),
        ("lineitem_discount", pa.string()),
        ("lineitem_sku", pa.string()),
        ("landing_site_raw", pa.string()),
        ("cancelled_at_raw", pa.string()),
        ("_source_file_sha256", pa.string()),
        ("_ingested_at", pa.string()),
    ]
)


def hash_customer_email(email: str | None, salt: str = "") -> str | None:
    """Return ``sha256_hex(salt + lower(trim(email)))`` or ``None`` if blank."""
    if email is None:
        return None
    normalized = email.strip().lower()
    if not normalized:
        return None
    return hashlib.sha256(f"{salt}{normalized}".encode()).hexdigest()


def _resolve_customer_salt(brand: BrandConfig, env: Mapping[str, str] | None = None) -> str:
    salt_env = brand.privacy.customer_salt_env
    if not salt_env:
        return ""
    environ = os.environ if env is None else env
    return environ.get(salt_env, "")


def ingest_shopify_orders(
    workspace: ClientWorkspace,
    brand: BrandConfig,
    *,
    ingested_at: str,
    env: Mapping[str, str] | None = None,
) -> tuple[ShopifySourceManifest, list[str]]:
    """Parse ``raw/shopify_orders.csv`` and land ``parquet/raw/shopify_orders.parquet``."""
    csv_path = workspace.shopify_orders_csv
    raw_bytes = csv_path.read_bytes()
    file_sha = sha256_bytes(raw_bytes)
    text, encoding = decode_csv_bytes(raw_bytes, source=SOURCE_NAME, allow_utf16le_tsv=False)

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise IngestError(
            EXO_ING_MISSING_COLUMN,
            "Shopify CSV file is empty; header row missing.",
            source=SOURCE_NAME,
        ) from exc

    trimmed_headers = [h.strip() for h in raw_header]
    header_index: dict[str, int] = {}
    dropped_columns: list[str] = []
    for idx, name in enumerate(trimmed_headers):
        if name in ALLOWLISTED_HEADERS:
            if name not in header_index:
                header_index[name] = idx
        elif name:
            dropped_columns.append(name)

    missing = [col for col in REQUIRED_HEADERS if col not in header_index]
    if missing:
        raise IngestError(
            EXO_ING_MISSING_COLUMN,
            f"Missing required Shopify column(s): {', '.join(missing)}",
            source=SOURCE_NAME,
        )

    order_id_fallback = "Id" not in header_index
    salt = _resolve_customer_salt(brand, env=env)
    warnings: list[str] = []

    cols: dict[str, list[object]] = {field.name: [] for field in SHOPIFY_PARQUET_SCHEMA}
    rows_read = 0
    rows_blank = 0

    idx_name = header_index["Name"]
    idx_id = header_index.get("Id")
    idx_email = header_index["Email"]
    idx_fin_status = header_index["Financial Status"]
    idx_created = header_index["Created at"]
    idx_currency = header_index.get("Currency")
    idx_subtotal = header_index["Subtotal"]
    idx_shipping = header_index["Shipping"]
    idx_taxes = header_index["Taxes"]
    idx_total = header_index["Total"]
    idx_disc_code = header_index.get("Discount Code")
    idx_disc_amt = header_index["Discount Amount"]
    idx_refunded = header_index["Refunded Amount"]
    idx_qty = header_index["Lineitem quantity"]
    idx_li_name = header_index["Lineitem name"]
    idx_li_price = header_index["Lineitem price"]
    idx_li_disc = header_index.get("Lineitem discount")
    idx_sku = header_index["Lineitem sku"]
    idx_landing = header_index.get("Landing Site")
    idx_cancelled = header_index.get("Cancelled at")

    for row_num, row in enumerate(reader, start=1):
        rows_read += 1
        if is_blank_row(row):
            rows_blank += 1
            continue

        order_name = cell_or_none(row, idx_name)
        order_id = order_name if order_id_fallback else cell_or_none(row, idx_id)
        customer_key = hash_customer_email(cell_or_none(row, idx_email), salt=salt)
        currency_val = cell_or_none(row, idx_currency)
        if currency_val is not None and currency_val.strip() != brand.currency:
            raise IngestError(
                EXO_ING_CURRENCY,
                f"Shopify order currency {currency_val.strip()!r} at row {row_num} does not "
                f"match brand.yaml currency {brand.currency!r}.",
                source=SOURCE_NAME,
            )

        subtotal_val = cell_or_none(row, idx_subtotal)
        shipping_val = cell_or_none(row, idx_shipping)
        taxes_val = cell_or_none(row, idx_taxes)
        total_val = cell_or_none(row, idx_total)
        disc_amt_val = cell_or_none(row, idx_disc_amt)
        refunded_val = cell_or_none(row, idx_refunded)
        li_price_val = cell_or_none(row, idx_li_price)
        li_disc_val = cell_or_none(row, idx_li_disc)

        for header_name, val in (
            ("Subtotal", subtotal_val),
            ("Shipping", shipping_val),
            ("Taxes", taxes_val),
            ("Total", total_val),
            ("Discount Amount", disc_amt_val),
            ("Refunded Amount", refunded_val),
            ("Lineitem price", li_price_val),
            ("Lineitem discount", li_disc_val),
        ):
            check_money_locale(val, source=SOURCE_NAME, column=header_name, row_num=row_num)

        cols["_source_row_num"].append(row_num)
        cols["order_name"].append(order_name)
        cols["order_id"].append(order_id)
        cols["customer_key"].append(customer_key)
        cols["financial_status"].append(cell_or_none(row, idx_fin_status))
        cols["created_at_raw"].append(cell_or_none(row, idx_created))
        cols["order_currency"].append(currency_val.strip() if currency_val is not None else None)
        cols["subtotal"].append(subtotal_val)
        cols["shipping"].append(shipping_val)
        cols["taxes"].append(taxes_val)
        cols["total"].append(total_val)
        cols["discount_code"].append(cell_or_none(row, idx_disc_code))
        cols["discount_amount"].append(disc_amt_val)
        cols["refunded_amount"].append(refunded_val)
        cols["lineitem_quantity"].append(cell_or_none(row, idx_qty))
        cols["lineitem_name"].append(cell_or_none(row, idx_li_name))
        cols["lineitem_price"].append(li_price_val)
        cols["lineitem_discount"].append(li_disc_val)
        cols["lineitem_sku"].append(cell_or_none(row, idx_sku))
        cols["landing_site_raw"].append(cell_or_none(row, idx_landing))
        cols["cancelled_at_raw"].append(cell_or_none(row, idx_cancelled))
        cols["_source_file_sha256"].append(file_sha)
        cols["_ingested_at"].append(ingested_at)

    output_path = workspace.path("parquet", "raw", "shopify_orders.parquet")
    write_parquet_atomic(output_path, cols, SHOPIFY_PARQUET_SCHEMA)

    rows_emitted = len(cols["_source_row_num"])
    manifest = ShopifySourceManifest(
        path=workspace.relative(csv_path),
        sha256=file_sha,
        encoding=encoding,
        header_row_index=0,
        rows_read=rows_read,
        rows_filtered=RowsFiltered(summary=0, blank=rows_blank),
        rows_emitted=rows_emitted,
        order_id_fallback=order_id_fallback,
        dropped_columns=dropped_columns,
        output=workspace.relative(output_path),
    )
    return manifest, warnings
