"""Renderer protocol and result types for decoupled deck generation.

All renderers consume only a validated :class:`exodus.payload.models.DeckPayload`
and optional brand asset paths.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Protocol

from exodus.payload.models import DeckPayload


@dataclass(frozen=True, slots=True)
class RenderResult:
    """Metadata describing a completed deck render."""

    output_path: Path
    format: str
    slide_count: int
    chart_assets: list[str] = field(default_factory=list)
    font_used: str = "Carlito"


class DeckRenderer(Protocol):
    """Protocol implemented by all presentation renderers (PPTX, Google Slides, etc.)."""

    format: ClassVar[str]

    def render(
        self,
        payload: DeckPayload,
        output_path: Path,
        *,
        assets_dir: Path | None = None,
    ) -> RenderResult:
        """Render ``payload`` to ``output_path`` and return a :class:`RenderResult`."""
        ...
