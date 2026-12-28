"""Orchestrate pre-dbt ingestion of all four client sources and atomic manifest emission."""

from __future__ import annotations

from collections.abc import Mapping

from exodus import __version__ as EXODUS_VERSION
from exodus.config.brand import BrandConfig, load_brand_config
from exodus.config.workspace import ClientWorkspace
from exodus.ingest.errors import resolve_ingested_at
from exodus.ingest.google import ingest_google_ads
from exodus.ingest.manifest import IngestManifest, IngestSources, write_ingest_manifest
from exodus.ingest.meta import ingest_meta_ads
from exodus.ingest.shopify import ingest_shopify_orders
from exodus.ingest.utm_map import ingest_campaign_utm_map


def ingest_client(
    workspace: ClientWorkspace,
    *,
    brand: BrandConfig | None = None,
    env: Mapping[str, str] | None = None,
) -> IngestManifest:
    """Ingest all four CSV sources for ``workspace`` and write ``_ingest_manifest.json``.

    Enforces the Git boundary guardrail for non-demo clients, creates runtime
    directories, lands canonical raw Parquet files, and atomically writes the
    validated manifest.
    """
    workspace.enforce_git_boundary()
    workspace.ensure_runtime_dirs()

    resolved_brand = load_brand_config(workspace) if brand is None else brand
    ingested_at = resolve_ingested_at(env=env)

    shopify_manifest, shopify_warnings = ingest_shopify_orders(
        workspace, resolved_brand, ingested_at=ingested_at, env=env
    )
    meta_manifest, meta_warnings = ingest_meta_ads(
        workspace, resolved_brand, ingested_at=ingested_at
    )
    google_manifest, google_warnings = ingest_google_ads(
        workspace, resolved_brand, ingested_at=ingested_at
    )
    utm_manifest, utm_warnings = ingest_campaign_utm_map(workspace, ingested_at=ingested_at)

    manifest = IngestManifest(
        schema_version="1.0.0",
        client_slug=workspace.client_slug,
        ingested_at=ingested_at,
        exodus_version=EXODUS_VERSION,
        reporting_timezone=resolved_brand.reporting_timezone,
        brand_currency=resolved_brand.currency,
        sources=IngestSources(
            shopify_orders=shopify_manifest,
            meta_ads=meta_manifest,
            google_ads=google_manifest,
            campaign_utm_map=utm_manifest,
        ),
        warnings=[*shopify_warnings, *meta_warnings, *google_warnings, *utm_warnings],
    )
    write_ingest_manifest(manifest, workspace.manifest_path)
    return manifest
