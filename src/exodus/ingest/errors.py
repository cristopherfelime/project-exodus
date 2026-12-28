"""Ingest error codes and shared decoding, validation, and atomic Parquet helpers."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

EXO_ING_ENCODING = "EXO-ING-ENCODING"
EXO_ING_LOCALE = "EXO-ING-LOCALE"
EXO_ING_MISSING_COLUMN = "EXO-ING-MISSING-COLUMN"
EXO_ING_META_CURRENCY = "EXO-ING-META-CURRENCY"
EXO_ING_META_RANGE = "EXO-ING-META-RANGE"
EXO_ING_GOOGLE_HEADER = "EXO-ING-GOOGLE-HEADER"
EXO_ING_CURRENCY = "EXO-ING-CURRENCY"

# European comma-decimal monetary formats such as "1.234,56", "12.345.678,90", or "48,50".
_EU_MONEY_RE = re.compile(r"^(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}$")
_CURRENCY_STRIP_RE = re.compile(r"(?:US\$|USD|EUR|GBP|CAD|AUD|[€$£¥\s+\-])", re.IGNORECASE)
_UTF8_BOM = b"\xef\xbb\xbf"
_UTF16LE_BOM = b"\xff\xfe"
_UTF16BE_BOM = b"\xfe\xff"
_UTF32LE_BOM = b"\xff\xfe\x00\x00"
_UTF32BE_BOM = b"\x00\x00\xfe\xff"


class IngestError(ValueError):
    """Structured pre-dbt ingest failure carrying a contract error code."""

    def __init__(self, code: str, message: str, *, source: str | None = None) -> None:
        self.code = code
        self.source = source
        self.detail = message
        prefix = f"[{code}]" if source is None else f"[{code}] ({source})"
        super().__init__(f"{prefix} {message}")


def sha256_bytes(data: bytes) -> str:
    """Return the lowercase 64-character SHA-256 hex digest of ``data``."""
    return hashlib.sha256(data).hexdigest()


def resolve_ingested_at(env: Mapping[str, str] | None = None) -> str:
    """Return UTC ISO-8601 timestamp honoring ``SOURCE_DATE_EPOCH`` when set."""
    environ = os.environ if env is None else env
    raw_epoch = environ.get("SOURCE_DATE_EPOCH", "").strip()
    if raw_epoch:
        try:
            dt = datetime.fromtimestamp(int(raw_epoch), tz=UTC)
        except ValueError as exc:
            raise ValueError(f"Invalid SOURCE_DATE_EPOCH value {raw_epoch!r}") from exc
    else:
        dt = datetime.now(tz=UTC).replace(microsecond=0)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def decode_csv_bytes(
    raw_bytes: bytes,
    *,
    source: str,
    allow_utf16le_tsv: bool = False,
) -> tuple[str, str]:
    """Decode raw CSV bytes according to contract encoding rules.

    Returns ``(decoded_text, encoding_label)`` with any BOM stripped.
    Raises :class:`IngestError` with ``EXO-ING-ENCODING`` for unsupported encodings.
    """
    if raw_bytes.startswith((_UTF32LE_BOM, _UTF32BE_BOM, _UTF16BE_BOM)):
        raise IngestError(
            EXO_ING_ENCODING,
            "Unsupported Unicode BOM (expected UTF-8, UTF-8-BOM"
            + (", or UTF-16LE TSV" if allow_utf16le_tsv else "")
            + ").",
            source=source,
        )

    if raw_bytes.startswith(_UTF16LE_BOM):
        if not allow_utf16le_tsv:
            raise IngestError(
                EXO_ING_ENCODING,
                "UTF-16LE encoding is only accepted for Google Ads TSV exports.",
                source=source,
            )
        try:
            text = raw_bytes.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise IngestError(
                EXO_ING_ENCODING,
                f"Failed to decode UTF-16LE file: {exc}",
                source=source,
            ) from exc
        return text, "utf-16-le"

    if raw_bytes.startswith(_UTF8_BOM):
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise IngestError(
                EXO_ING_ENCODING,
                f"Failed to decode UTF-8-BOM file: {exc}",
                source=source,
            ) from exc
        if "\x00" in text:
            raise IngestError(
                EXO_ING_ENCODING,
                "Null byte detected in UTF-8-BOM file; unsupported binary or UTF-16 encoding.",
                source=source,
            )
        return text, "utf-8-sig"

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IngestError(
            EXO_ING_ENCODING,
            f"Unsupported file encoding (expected UTF-8): {exc}",
            source=source,
        ) from exc
    if "\x00" in text:
        raise IngestError(
            EXO_ING_ENCODING,
            "Null byte detected in text stream; file appears to be UTF-16 without BOM or binary.",
            source=source,
        )
    return text, "utf-8"


def check_money_locale(
    value: str | None,
    *,
    source: str,
    column: str,
    row_num: int,
) -> None:
    """Reject European comma-decimal money cells with ``EXO-ING-LOCALE``."""
    if value is None:
        return
    stripped = value.strip()
    if not stripped or stripped in {"--", "-"}:
        return
    cleaned = _CURRENCY_STRIP_RE.sub("", stripped)
    if _EU_MONEY_RE.fullmatch(cleaned):
        raise IngestError(
            EXO_ING_LOCALE,
            f"European comma-decimal monetary format {value!r} detected in column {column!r} "
            f"at data row {row_num}; expected '.' decimal and ',' thousands separators.",
            source=source,
        )


def cell_or_none(row: Sequence[str], index: int | None) -> str | None:
    """Return ``row[index]`` or ``None`` if out of bounds or blank/whitespace-only."""
    if index is None or index >= len(row):
        return None
    raw = row[index]
    if not raw or not raw.strip():
        return None
    return raw


def is_blank_row(row: Sequence[str]) -> bool:
    """Return True if a CSV row has no non-whitespace cells."""
    return not row or all(not cell.strip() for cell in row)


def write_parquet_atomic(
    output_path: Path,
    columns: Mapping[str, Sequence[object]],
    schema: pa.Schema,
) -> None:
    """Write a PyArrow table atomically to ``output_path`` via a sibling temp file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    arrays = [pa.array(columns[field.name], type=field.type) for field in schema]
    table = pa.Table.from_arrays(arrays, schema=schema)
    tmp_path = output_path.parent / f".{output_path.name}.{os.getpid()}.tmp"
    try:
        pq.write_table(table, tmp_path)
        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
