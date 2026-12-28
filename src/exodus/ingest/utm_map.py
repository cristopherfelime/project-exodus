"""Pre-dbt ingest for per-client campaign-to-UTM mapping seed (``seeds/campaign_utm_map.csv``)."""

from __future__ import annotations

import csv
import io

import pyarrow as pa

from exodus.config.workspace import ClientWorkspace
from exodus.ingest.errors import (
    EXO_ING_MISSING_COLUMN,
    IngestError,
    cell_or_none,
    decode_csv_bytes,
    is_blank_row,
    sha256_bytes,
    write_parquet_atomic,
)
from exodus.ingest.manifest import RowsFiltered, UtmMapSourceManifest

SOURCE_NAME = "campaign_utm_map"

REQUIRED_HEADERS: tuple[str, ...] = (
    "channel",
    "platform_campaign_id",
    "platform_campaign_name",
    "utm_source_norm",
    "utm_medium_norm",
    "utm_campaign_norm",
)

OPTIONAL_HEADERS: tuple[str, ...] = ("segment", "notes")

ALLOWLISTED_HEADERS: frozenset[str] = frozenset(REQUIRED_HEADERS) | frozenset(OPTIONAL_HEADERS)

UTM_MAP_PARQUET_SCHEMA = pa.schema(
    [
        ("_source_row_num", pa.int64()),
        ("channel", pa.string()),
        ("platform_campaign_id", pa.string()),
        ("platform_campaign_name", pa.string()),
        ("utm_source_norm", pa.string()),
        ("utm_medium_norm", pa.string()),
        ("utm_campaign_norm", pa.string()),
        ("segment", pa.string()),
        ("notes", pa.string()),
        ("_source_file_sha256", pa.string()),
        ("_ingested_at", pa.string()),
    ]
)


def ingest_campaign_utm_map(
    workspace: ClientWorkspace,
    *,
    ingested_at: str,
) -> tuple[UtmMapSourceManifest, list[str]]:
    """Parse ``seeds/campaign_utm_map.csv`` and land ``parquet/raw/campaign_utm_map.parquet``."""
    csv_path = workspace.campaign_utm_map_csv
    raw_bytes = csv_path.read_bytes()
    file_sha = sha256_bytes(raw_bytes)
    text, encoding = decode_csv_bytes(raw_bytes, source=SOURCE_NAME, allow_utf16le_tsv=False)

    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        raw_header = next(reader)
    except StopIteration as exc:
        raise IngestError(
            EXO_ING_MISSING_COLUMN,
            "Campaign UTM map CSV is empty; header row missing.",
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
            f"Missing required campaign_utm_map column(s): {', '.join(missing)}",
            source=SOURCE_NAME,
        )

    cols: dict[str, list[object]] = {field.name: [] for field in UTM_MAP_PARQUET_SCHEMA}
    rows_read = 0
    rows_blank = 0

    idx_channel = header_index["channel"]
    idx_camp_id = header_index["platform_campaign_id"]
    idx_camp_name = header_index["platform_campaign_name"]
    idx_source = header_index["utm_source_norm"]
    idx_medium = header_index["utm_medium_norm"]
    idx_campaign = header_index["utm_campaign_norm"]
    idx_segment = header_index.get("segment")
    idx_notes = header_index.get("notes")

    for row_num, row in enumerate(reader, start=1):
        rows_read += 1
        if is_blank_row(row):
            rows_blank += 1
            continue

        cols["_source_row_num"].append(row_num)
        cols["channel"].append(cell_or_none(row, idx_channel))
        cols["platform_campaign_id"].append(cell_or_none(row, idx_camp_id))
        cols["platform_campaign_name"].append(cell_or_none(row, idx_camp_name))
        cols["utm_source_norm"].append(cell_or_none(row, idx_source))
        cols["utm_medium_norm"].append(cell_or_none(row, idx_medium))
        cols["utm_campaign_norm"].append(cell_or_none(row, idx_campaign))
        cols["segment"].append(cell_or_none(row, idx_segment))
        cols["notes"].append(cell_or_none(row, idx_notes))
        cols["_source_file_sha256"].append(file_sha)
        cols["_ingested_at"].append(ingested_at)

    output_path = workspace.path("parquet", "raw", "campaign_utm_map.parquet")
    write_parquet_atomic(output_path, cols, UTM_MAP_PARQUET_SCHEMA)

    rows_emitted = len(cols["_source_row_num"])
    manifest = UtmMapSourceManifest(
        path=workspace.relative(csv_path),
        sha256=file_sha,
        encoding=encoding,
        header_row_index=0,
        rows_read=rows_read,
        rows_filtered=RowsFiltered(summary=0, blank=rows_blank),
        rows_emitted=rows_emitted,
        dropped_columns=dropped_columns,
        output=workspace.relative(output_path),
    )
    return manifest, []
