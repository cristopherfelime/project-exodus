"""Pre-dbt ingest for Meta Ads CSV (``raw/meta_ads.csv``)."""

from __future__ import annotations

import csv
import io
import re

import pyarrow as pa

from exodus.config.brand import BrandConfig
from exodus.config.workspace import ClientWorkspace
from exodus.ingest.errors import (
    EXO_ING_META_CURRENCY,
    EXO_ING_META_RANGE,
    EXO_ING_MISSING_COLUMN,
    IngestError,
    cell_or_none,
    check_money_locale,
    decode_csv_bytes,
    is_blank_row,
    sha256_bytes,
    write_parquet_atomic,
)
from exodus.ingest.manifest import MetaSourceManifest, RowsFiltered

SOURCE_NAME = "meta_ads"

AMOUNT_SPENT_RE = re.compile(r"^Amount spent \(([A-Z]{3})\)$")
SUMMARY_CAMPAIGN_RE = re.compile(r"^(?:Total|Results from)\b", re.IGNORECASE)

REQUIRED_FIXED_HEADERS: tuple[str, ...] = (
    "Reporting starts",
    "Reporting ends",
    "Campaign name",
    "Campaign ID",
    "Impressions",
    "Link clicks",
    "Purchases",
    "Purchase conversion value",
)

OPTIONAL_HEADERS: tuple[str, ...] = (
    "Attribution setting",
    "Reach",
)

ALLOWLISTED_FIXED: frozenset[str] = frozenset(REQUIRED_FIXED_HEADERS) | frozenset(OPTIONAL_HEADERS)

META_PARQUET_SCHEMA = pa.schema(
    [
        ("_source_row_num", pa.int64()),
        ("reporting_starts", pa.string()),
        ("reporting_ends", pa.string()),
        ("campaign_name", pa.string()),
        ("campaign_id", pa.string()),
        ("attribution_setting", pa.string()),
        ("amount_spent_raw", pa.string()),
        ("account_currency", pa.string()),
        ("impressions", pa.string()),
        ("reach", pa.string()),
        ("link_clicks", pa.string()),
        ("purchases", pa.string()),
        ("purchase_conversion_value", pa.string()),
        ("_source_file_sha256", pa.string()),
        ("_ingested_at", pa.string()),
    ]
)


def ingest_meta_ads(
    workspace: ClientWorkspace,
    brand: BrandConfig,
    *,
    ingested_at: str,
) -> tuple[MetaSourceManifest, list[str]]:
    """Parse ``raw/meta_ads.csv`` and land ``parquet/raw/meta_ads.parquet``."""
    csv_path = workspace.meta_ads_csv
    raw_bytes = csv_path.read_bytes()
    file_sha = sha256_bytes(raw_bytes)
    text, encoding = decode_csv_bytes(raw_bytes, source=SOURCE_NAME, allow_utf16le_tsv=False)

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise IngestError(
            EXO_ING_MISSING_COLUMN,
            "Meta Ads CSV file is empty; header row missing.",
            source=SOURCE_NAME,
        ) from exc

    trimmed_headers = [h.strip() for h in raw_header]
    header_index: dict[str, int] = {}
    amount_spent_matches: list[tuple[int, str, str]] = []
    dropped_columns: list[str] = []

    for idx, name in enumerate(trimmed_headers):
        match = AMOUNT_SPENT_RE.fullmatch(name)
        if match:
            amount_spent_matches.append((idx, name, match.group(1)))
            continue
        if name in ALLOWLISTED_FIXED:
            if name not in header_index:
                header_index[name] = idx
        elif name:
            dropped_columns.append(name)

    if len(amount_spent_matches) != 1:
        raise IngestError(
            EXO_ING_META_CURRENCY,
            f"Expected exactly one 'Amount spent (CUR)' header in Meta Ads CSV, "
            f"found {len(amount_spent_matches)}.",
            source=SOURCE_NAME,
        )

    idx_amount_spent, amount_spent_header, detected_currency = amount_spent_matches[0]
    if detected_currency != brand.currency:
        raise IngestError(
            EXO_ING_META_CURRENCY,
            f"Meta Ads currency {detected_currency!r} from header {amount_spent_header!r} "
            f"does not match brand.yaml currency {brand.currency!r}.",
            source=SOURCE_NAME,
        )

    missing = [col for col in REQUIRED_FIXED_HEADERS if col not in header_index]
    if missing:
        raise IngestError(
            EXO_ING_MISSING_COLUMN,
            f"Missing required Meta Ads column(s): {', '.join(missing)}",
            source=SOURCE_NAME,
        )

    cols: dict[str, list[object]] = {field.name: [] for field in META_PARQUET_SCHEMA}
    rows_read = 0
    rows_summary = 0
    rows_blank = 0
    observed_attribution_settings: set[str] = set()

    idx_starts = header_index["Reporting starts"]
    idx_ends = header_index["Reporting ends"]
    idx_camp_name = header_index["Campaign name"]
    idx_camp_id = header_index["Campaign ID"]
    idx_attr = header_index.get("Attribution setting")
    idx_impr = header_index["Impressions"]
    idx_reach = header_index.get("Reach")
    idx_clicks = header_index["Link clicks"]
    idx_purchases = header_index["Purchases"]
    idx_conv_val = header_index["Purchase conversion value"]

    for row_num, row in enumerate(reader, start=1):
        rows_read += 1
        if is_blank_row(row):
            rows_blank += 1
            continue

        reporting_starts = cell_or_none(row, idx_starts)
        reporting_ends = cell_or_none(row, idx_ends)
        campaign_id = cell_or_none(row, idx_camp_id)
        campaign_name = cell_or_none(row, idx_camp_name)

        if (
            campaign_id is None
            or reporting_starts is None
            or (campaign_name is not None and SUMMARY_CAMPAIGN_RE.match(campaign_name.strip()))
        ):
            rows_summary += 1
            continue

        if reporting_ends is None or reporting_starts.strip() != reporting_ends.strip():
            raise IngestError(
                EXO_ING_META_RANGE,
                f"Non-daily Meta Ads row at data row {row_num} "
                f"(Reporting starts={reporting_starts!r}, Reporting ends={reporting_ends!r}). "
                "Re-export Meta Ads with the Day time breakdown enabled.",
                source=SOURCE_NAME,
            )

        amount_spent_val = cell_or_none(row, idx_amount_spent)
        conv_val = cell_or_none(row, idx_conv_val)
        check_money_locale(
            amount_spent_val, source=SOURCE_NAME, column=amount_spent_header, row_num=row_num
        )
        check_money_locale(
            conv_val, source=SOURCE_NAME, column="Purchase conversion value", row_num=row_num
        )

        attr_val = cell_or_none(row, idx_attr)
        if attr_val is not None:
            observed_attribution_settings.add(attr_val.strip())

        cols["_source_row_num"].append(row_num)
        cols["reporting_starts"].append(reporting_starts.strip())
        cols["reporting_ends"].append(reporting_ends.strip())
        cols["campaign_name"].append(campaign_name)
        cols["campaign_id"].append(campaign_id.strip())
        cols["attribution_setting"].append(attr_val.strip() if attr_val is not None else None)
        cols["amount_spent_raw"].append(amount_spent_val)
        cols["account_currency"].append(detected_currency)
        cols["impressions"].append(cell_or_none(row, idx_impr))
        cols["reach"].append(cell_or_none(row, idx_reach))
        cols["link_clicks"].append(cell_or_none(row, idx_clicks))
        cols["purchases"].append(cell_or_none(row, idx_purchases))
        cols["purchase_conversion_value"].append(conv_val)
        cols["_source_file_sha256"].append(file_sha)
        cols["_ingested_at"].append(ingested_at)

    warnings: list[str] = []
    expected_attr = brand.attribution.meta_attribution_setting
    unexpected_attrs = sorted(s for s in observed_attribution_settings if s != expected_attr)
    if unexpected_attrs:
        warnings.append(
            f"Meta Ads attribution setting {unexpected_attrs!r} differs from brand.yaml "
            f"expected setting {expected_attr!r}."
        )

    output_path = workspace.path("parquet", "raw", "meta_ads.parquet")
    write_parquet_atomic(output_path, cols, META_PARQUET_SCHEMA)

    rows_emitted = len(cols["_source_row_num"])
    manifest = MetaSourceManifest(
        path=workspace.relative(csv_path),
        sha256=file_sha,
        encoding=encoding,
        header_row_index=0,
        detected_currency=detected_currency,
        attribution_settings=sorted(observed_attribution_settings),
        rows_read=rows_read,
        rows_filtered=RowsFiltered(summary=rows_summary, blank=rows_blank),
        rows_emitted=rows_emitted,
        dropped_columns=dropped_columns,
        output=workspace.relative(output_path),
    )
    return manifest, warnings
