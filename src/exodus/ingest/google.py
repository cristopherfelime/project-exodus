"""Pre-dbt ingest for Google Ads CSV/TSV (``raw/google_ads.csv``)."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime

import pyarrow as pa

from exodus.config.brand import BrandConfig
from exodus.config.workspace import ClientWorkspace
from exodus.ingest.errors import (
    EXO_ING_CURRENCY,
    EXO_ING_GOOGLE_HEADER,
    EXO_ING_MISSING_COLUMN,
    IngestError,
    cell_or_none,
    check_money_locale,
    decode_csv_bytes,
    is_blank_row,
    sha256_bytes,
    write_parquet_atomic,
)
from exodus.ingest.manifest import DateRange, GoogleSourceManifest, RowsFiltered

SOURCE_NAME = "google_ads"
MAX_SCAN_LINES = 20

DATE_RANGE_RE = re.compile(r'^"?([A-Z][a-z]+ \d{1,2}, \d{4})\s*-\s*([A-Z][a-z]+ \d{1,2}, \d{4})"?$')
TOTAL_ROW_RE = re.compile(r"^\s*Total:", re.IGNORECASE)

REQUIRED_HEADERS: tuple[str, ...] = (
    "Day",
    "Campaign ID",
    "Campaign",
    "Campaign type",
    "Cost",
    "Impressions",
    "Clicks",
    "Conversions",
    "Conv. value",
)

OPTIONAL_HEADERS: tuple[str, ...] = ("Currency code",)

ALLOWLISTED_HEADERS: frozenset[str] = frozenset(REQUIRED_HEADERS) | frozenset(OPTIONAL_HEADERS)

GOOGLE_PARQUET_SCHEMA = pa.schema(
    [
        ("_source_row_num", pa.int64()),
        ("day", pa.string()),
        ("campaign_id", pa.string()),
        ("campaign_name", pa.string()),
        ("campaign_type", pa.string()),
        ("currency_code", pa.string()),
        ("cost", pa.string()),
        ("impressions", pa.string()),
        ("clicks", pa.string()),
        ("conversions", pa.string()),
        ("conv_value", pa.string()),
        ("_source_file_sha256", pa.string()),
        ("_ingested_at", pa.string()),
    ]
)


def _detect_header_and_delimiter(
    text: str, encoding: str
) -> tuple[int, str, list[list[str]], list[str]]:
    """Scan up to ``MAX_SCAN_LINES`` lines to locate the header row containing Campaign and Day."""
    candidate_delims = ("\t", ",") if encoding == "utf-16-le" else (",", "\t")
    for delim in candidate_delims:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim)
        preamble: list[list[str]] = []
        for idx, row in enumerate(reader):
            if idx >= MAX_SCAN_LINES:
                break
            trimmed = [c.strip() for c in row]
            if "Campaign" in trimmed and "Day" in trimmed:
                return idx, delim, preamble, trimmed
            preamble.append(row)
    raise IngestError(
        EXO_ING_GOOGLE_HEADER,
        f"Could not find Google Ads header row containing both 'Campaign' and 'Day' "
        f"within the first {MAX_SCAN_LINES} lines.",
        source=SOURCE_NAME,
    )


def _parse_preamble(preamble: list[list[str]]) -> tuple[str | None, DateRange | None]:
    report_title: str | None = None
    preamble_date_range: DateRange | None = None
    for idx, row in enumerate(preamble):
        non_empty = [c.strip() for c in row if c.strip()]
        if not non_empty:
            continue
        joined = non_empty[0] if len(non_empty) == 1 else ", ".join(non_empty)
        if idx == 0:
            report_title = joined
        match = DATE_RANGE_RE.fullmatch(joined)
        if match and preamble_date_range is None:
            try:
                start_dt = datetime.strptime(match.group(1), "%B %d, %Y")
                end_dt = datetime.strptime(match.group(2), "%B %d, %Y")
                preamble_date_range = DateRange(
                    start=start_dt.strftime("%Y-%m-%d"),
                    end=end_dt.strftime("%Y-%m-%d"),
                )
            except ValueError:
                pass
    return report_title, preamble_date_range


def _is_total_summary_row(row: list[str]) -> bool:
    return any(idx < len(row) and TOTAL_ROW_RE.match(row[idx]) for idx in (0, 1))


def ingest_google_ads(
    workspace: ClientWorkspace,
    brand: BrandConfig,
    *,
    ingested_at: str,
) -> tuple[GoogleSourceManifest, list[str]]:
    """Parse ``raw/google_ads.csv`` and land ``parquet/raw/google_ads.parquet``."""
    csv_path = workspace.google_ads_csv
    raw_bytes = csv_path.read_bytes()
    file_sha = sha256_bytes(raw_bytes)
    text, encoding = decode_csv_bytes(raw_bytes, source=SOURCE_NAME, allow_utf16le_tsv=True)

    header_row_index, delimiter, preamble_rows, trimmed_headers = _detect_header_and_delimiter(
        text, encoding
    )
    report_title, preamble_date_range = _parse_preamble(preamble_rows)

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
            f"Missing required Google Ads column(s): {', '.join(missing)}",
            source=SOURCE_NAME,
        )

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    for _ in range(header_row_index + 1):
        next(reader, None)

    cols: dict[str, list[object]] = {field.name: [] for field in GOOGLE_PARQUET_SCHEMA}
    rows_read = 0
    rows_summary = 0
    rows_blank = 0

    idx_day = header_index["Day"]
    idx_camp_id = header_index["Campaign ID"]
    idx_camp_name = header_index["Campaign"]
    idx_camp_type = header_index["Campaign type"]
    idx_currency = header_index.get("Currency code")
    idx_cost = header_index["Cost"]
    idx_impr = header_index["Impressions"]
    idx_clicks = header_index["Clicks"]
    idx_conv = header_index["Conversions"]
    idx_conv_val = header_index["Conv. value"]

    for row_num, row in enumerate(reader, start=1):
        rows_read += 1
        if is_blank_row(row):
            rows_blank += 1
            continue
        if _is_total_summary_row(row):
            rows_summary += 1
            continue

        currency_val = cell_or_none(row, idx_currency)
        if currency_val is not None and currency_val.strip() != brand.currency:
            raise IngestError(
                EXO_ING_CURRENCY,
                f"Google Ads currency {currency_val.strip()!r} at data row {row_num} does not "
                f"match brand.yaml currency {brand.currency!r}.",
                source=SOURCE_NAME,
            )

        cost_val = cell_or_none(row, idx_cost)
        conv_val = cell_or_none(row, idx_conv_val)
        check_money_locale(cost_val, source=SOURCE_NAME, column="Cost", row_num=row_num)
        check_money_locale(conv_val, source=SOURCE_NAME, column="Conv. value", row_num=row_num)

        cols["_source_row_num"].append(row_num)
        cols["day"].append(cell_or_none(row, idx_day))
        cols["campaign_id"].append(cell_or_none(row, idx_camp_id))
        cols["campaign_name"].append(cell_or_none(row, idx_camp_name))
        cols["campaign_type"].append(cell_or_none(row, idx_camp_type))
        cols["currency_code"].append(currency_val.strip() if currency_val is not None else None)
        cols["cost"].append(cost_val)
        cols["impressions"].append(cell_or_none(row, idx_impr))
        cols["clicks"].append(cell_or_none(row, idx_clicks))
        cols["conversions"].append(cell_or_none(row, idx_conv))
        cols["conv_value"].append(conv_val)
        cols["_source_file_sha256"].append(file_sha)
        cols["_ingested_at"].append(ingested_at)

    output_path = workspace.path("parquet", "raw", "google_ads.parquet")
    write_parquet_atomic(output_path, cols, GOOGLE_PARQUET_SCHEMA)

    rows_emitted = len(cols["_source_row_num"])
    manifest = GoogleSourceManifest(
        path=workspace.relative(csv_path),
        sha256=file_sha,
        encoding=encoding,
        header_row_index=header_row_index,
        report_title=report_title,
        preamble_date_range=preamble_date_range,
        rows_read=rows_read,
        rows_filtered=RowsFiltered(summary=rows_summary, blank=rows_blank),
        rows_emitted=rows_emitted,
        dropped_columns=dropped_columns,
        output=workspace.relative(output_path),
    )
    return manifest, []
