"""Parse dbt ``run_results.json`` into structured test outcomes for DQ merging."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict


class DbtTestOutcome(BaseModel):
    """Single dbt test execution result from ``run_results.json``."""

    model_config = ConfigDict(extra="forbid")

    unique_id: str
    test_name: str
    status: Literal["pass", "warn", "fail", "error", "skipped"]
    failures: int = 0
    execution_time_s: float = 0.0
    message: str | None = None
    failures_relation: str | None = None


class DbtRunSummary(BaseModel):
    """Aggregated summary of a ``dbt build`` invocation."""

    model_config = ConfigDict(extra="forbid")

    invocation_id: str
    generated_at: str
    elapsed_time_s: float
    models_passed: int
    models_failed: int
    pass_count: int
    warn_count: int
    error_count: int
    skipped_count: int
    test_outcomes: list[DbtTestOutcome]

    @property
    def overall_status(self) -> Literal["pass", "warn", "error"]:
        if self.error_count > 0 or self.models_failed > 0:
            return "error"
        if self.warn_count > 0:
            return "warn"
        return "pass"


def _extract_test_name(unique_id: str) -> str:
    """Convert ``test.exodus.assert_overlap_ratio_warn.<hash>`` -> ``assert_overlap_ratio_warn``."""
    parts = unique_id.split(".")
    if len(parts) >= 3 and parts[0] == "test":
        return parts[2]
    return parts[-1]


def parse_run_results(path: Path) -> DbtRunSummary:
    """Parse ``<dbt_target>/run_results.json`` into :class:`DbtRunSummary`."""
    if not path.is_file():
        raise FileNotFoundError(f"dbt run_results.json not found at {path}")

    raw = json.loads(path.read_text(encoding="utf-8"))
    metadata = raw.get("metadata", {})
    results = raw.get("results", [])

    models_passed = 0
    models_failed = 0
    pass_count = 0
    warn_count = 0
    error_count = 0
    skipped_count = 0
    test_outcomes: list[DbtTestOutcome] = []

    for entry in results:
        unique_id = str(entry.get("unique_id", ""))
        status = str(entry.get("status", "error")).lower()
        failures = int(entry.get("failures") or 0)
        exec_time = float(entry.get("execution_time") or 0.0)
        message = entry.get("message")

        if unique_id.startswith("model."):
            if status == "success":
                models_passed += 1
            elif status != "skipped":
                models_failed += 1
            continue

        if not unique_id.startswith("test."):
            continue

        test_name = _extract_test_name(unique_id)
        normalized_status: Literal["pass", "warn", "fail", "error", "skipped"]
        if status == "pass":
            normalized_status = "pass"
            pass_count += 1
        elif status == "warn":
            normalized_status = "warn"
            warn_count += 1
        elif status == "skipped":
            normalized_status = "skipped"
            skipped_count += 1
        elif status == "fail":
            normalized_status = "fail"
            error_count += 1
        else:
            normalized_status = "error"
            error_count += 1

        failures_relation = (
            f"dq_failures.{test_name}" if normalized_status in ("warn", "fail", "error") else None
        )
        test_outcomes.append(
            DbtTestOutcome(
                unique_id=unique_id,
                test_name=test_name,
                status=normalized_status,
                failures=failures,
                execution_time_s=exec_time,
                message=str(message) if message is not None else None,
                failures_relation=failures_relation,
            )
        )

    return DbtRunSummary(
        invocation_id=str(metadata.get("invocation_id", "")),
        generated_at=str(metadata.get("generated_at", "")),
        elapsed_time_s=float(raw.get("elapsed_time") or 0.0),
        models_passed=models_passed,
        models_failed=models_failed,
        pass_count=pass_count,
        warn_count=warn_count,
        error_count=error_count,
        skipped_count=skipped_count,
        test_outcomes=test_outcomes,
    )
