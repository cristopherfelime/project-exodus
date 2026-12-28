"""Deterministic commentary and optional verified BYOK editing."""

from .base import NarrativeEngine, compute_kpi_rag, compute_overall_rag
from .llm import (
    ByokLlmNarrativeAdapter,
    HttpxOpenAiCompatibleClient,
    LlmClient,
    verify_numeric_fidelity,
)
from .rules import DeterministicRuleEngine, detect_anomalies

__all__ = [
    "NarrativeEngine",
    "compute_kpi_rag",
    "compute_overall_rag",
    "DeterministicRuleEngine",
    "detect_anomalies",
    "ByokLlmNarrativeAdapter",
    "HttpxOpenAiCompatibleClient",
    "LlmClient",
    "verify_numeric_fidelity",
]
