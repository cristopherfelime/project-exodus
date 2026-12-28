"""Pre-dbt ingestion layer: structural CSV parsing, PII hashing, and raw Parquet landing."""

from exodus.ingest.errors import (
    EXO_ING_CURRENCY,
    EXO_ING_ENCODING,
    EXO_ING_GOOGLE_HEADER,
    EXO_ING_LOCALE,
    EXO_ING_META_CURRENCY,
    EXO_ING_META_RANGE,
    EXO_ING_MISSING_COLUMN,
    IngestError,
)
from exodus.ingest.google import ingest_google_ads
from exodus.ingest.manifest import (
    DateRange,
    GoogleSourceManifest,
    IngestManifest,
    IngestSources,
    MetaSourceManifest,
    RowsFiltered,
    ShopifySourceManifest,
    UtmMapSourceManifest,
    load_ingest_manifest,
    write_ingest_manifest,
)
from exodus.ingest.meta import ingest_meta_ads
from exodus.ingest.runner import ingest_client
from exodus.ingest.shopify import hash_customer_email, ingest_shopify_orders
from exodus.ingest.utm_map import ingest_campaign_utm_map

__all__ = [
    "EXO_ING_CURRENCY",
    "EXO_ING_ENCODING",
    "EXO_ING_GOOGLE_HEADER",
    "EXO_ING_LOCALE",
    "EXO_ING_META_CURRENCY",
    "EXO_ING_META_RANGE",
    "EXO_ING_MISSING_COLUMN",
    "DateRange",
    "GoogleSourceManifest",
    "IngestError",
    "IngestManifest",
    "IngestSources",
    "MetaSourceManifest",
    "RowsFiltered",
    "ShopifySourceManifest",
    "UtmMapSourceManifest",
    "hash_customer_email",
    "ingest_campaign_utm_map",
    "ingest_client",
    "ingest_google_ads",
    "ingest_meta_ads",
    "ingest_shopify_orders",
    "load_ingest_manifest",
    "write_ingest_manifest",
]
