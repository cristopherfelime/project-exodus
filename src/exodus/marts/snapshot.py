"""Read-only Pydantic v2 models for exported Parquet marts and merged DQ scorecards."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class DqCheckSnapshot(BaseModel):
    """Single data-quality check merging SQL scorecard observations with dbt test status."""

    model_config = ConfigDict(extra="forbid")

    check_id: str
    category: str
    severity_configured: str
    status: Literal["pass", "warn", "fail", "error", "skipped"]
    observed_value: float | None = None
    threshold_value: float | None = None
    failing_rows: int = 0
    failures_relation: str | None = None
    description: str


class DqExclusionsSnapshot(BaseModel):
    """Order/attribution exclusion diagnostics for Slide 8."""

    model_config = ConfigDict(extra="forbid")

    voided_orders: int = 0
    pending_orders: int = 0
    null_customer_key_orders: int = 0
    direct_or_organic_share: float = 0.0
    meta_sentinel_cells: int = 0


class DqScorecardSnapshot(BaseModel):
    """Merged dbt + SQL data-quality scorecard for one reporting month."""

    model_config = ConfigDict(extra="forbid")

    overall_status: Literal["pass", "warn", "error"]
    pass_count: int
    warn_count: int
    error_count: int
    skipped_count: int
    global_warn_count: int = 0
    global_error_count: int = 0
    checks: list[DqCheckSnapshot]
    exclusions: DqExclusionsSnapshot


class MartProvenance(BaseModel):
    """Lineage hashes linking raw manifest, dbt run, and exported mart Parquet files."""

    model_config = ConfigDict(extra="forbid")

    manifest_path: str
    manifest_sha256: str
    dbt_invocation_id: str
    marts_exported_at: str
    mart_sha256: dict[str, str]


class MartSnapshot(BaseModel):
    """Read-only snapshot of exported Parquet marts for one client and reporting month."""

    model_config = ConfigDict(extra="forbid")

    client_slug: str
    report_month: str
    prior_month: str
    monthly_kpis: list[dict[str, Any]]
    channel_matrix: list[dict[str, Any]]
    meta_campaigns: list[dict[str, Any]]
    google_campaigns: list[dict[str, Any]]
    product_refund_health: list[dict[str, Any]]
    dq: DqScorecardSnapshot
    provenance: MartProvenance
