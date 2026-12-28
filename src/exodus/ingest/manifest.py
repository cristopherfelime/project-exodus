"""``_ingest_manifest.json`` schema (Pydantic v2) and atomic persistence."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from exodus.config.workspace import CLIENT_SLUG_PATTERN

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
SHA256_PATTERN = r"^[0-9a-f]{64}$"
CURRENCY_PATTERN = r"^[A-Z]{3}$"
ISO_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


class _StrictManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RowsFiltered(_StrictManifestModel):
    summary: int = Field(default=0, ge=0)
    blank: int = Field(default=0, ge=0)


class DateRange(_StrictManifestModel):
    start: str = Field(pattern=ISO_DATE_PATTERN)
    end: str = Field(pattern=ISO_DATE_PATTERN)


class _BaseSourceManifest(_StrictManifestModel):
    path: str = Field(min_length=1)
    sha256: str = Field(pattern=SHA256_PATTERN)
    encoding: str = Field(min_length=1)
    header_row_index: int = Field(default=0, ge=0)
    rows_read: int = Field(ge=0)
    rows_filtered: RowsFiltered = Field(default_factory=RowsFiltered)
    rows_emitted: int = Field(ge=0)
    dropped_columns: list[str] = Field(default_factory=list)
    output: str = Field(min_length=1)

    @model_validator(mode="after")
    def _check_row_conservation(self) -> Self:
        expected = self.rows_read - (self.rows_filtered.summary + self.rows_filtered.blank)
        if self.rows_emitted != expected:
            raise ValueError(
                f"rows_emitted ({self.rows_emitted}) must equal rows_read ({self.rows_read}) "
                f"minus filtered rows ({self.rows_filtered.summary + self.rows_filtered.blank})"
            )
        return self


class ShopifySourceManifest(_BaseSourceManifest):
    order_id_fallback: bool = False


class MetaSourceManifest(_BaseSourceManifest):
    detected_currency: str = Field(pattern=CURRENCY_PATTERN)
    attribution_settings: list[str] = Field(default_factory=list)


class GoogleSourceManifest(_BaseSourceManifest):
    report_title: str | None = None
    preamble_date_range: DateRange | None = None


class UtmMapSourceManifest(_BaseSourceManifest):
    pass


class IngestSources(_StrictManifestModel):
    shopify_orders: ShopifySourceManifest
    meta_ads: MetaSourceManifest
    google_ads: GoogleSourceManifest
    campaign_utm_map: UtmMapSourceManifest


class IngestManifest(_StrictManifestModel):
    """Contract-validated ``parquet/raw/_ingest_manifest.json`` (schema ``1.0.0``)."""

    schema_version: str = "1.0.0"
    client_slug: str = Field(pattern=CLIENT_SLUG_PATTERN)
    ingested_at: str = Field(min_length=1)
    exodus_version: str = Field(min_length=1)
    reporting_timezone: str = Field(min_length=1)
    brand_currency: str = Field(pattern=CURRENCY_PATTERN)
    sources: IngestSources
    warnings: list[str] = Field(default_factory=list)

    @field_validator("schema_version")
    @classmethod
    def _semver(cls, value: str) -> str:
        if not SEMVER_RE.fullmatch(value):
            raise ValueError("schema_version must be semver MAJOR.MINOR.PATCH")
        return value


def write_ingest_manifest(manifest: IngestManifest, manifest_path: Path) -> Path:
    """Atomically write ``manifest`` as formatted UTF-8 LF JSON to ``manifest_path``."""
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest.model_dump(mode="json"), indent=2) + "\n"
    tmp_path = manifest_path.parent / f".{manifest_path.name}.{os.getpid()}.tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, manifest_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return manifest_path


def load_ingest_manifest(manifest_path: Path) -> IngestManifest:
    """Load and validate an existing ``_ingest_manifest.json``."""
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    return IngestManifest.model_validate(data)
