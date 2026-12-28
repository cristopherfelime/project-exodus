"""Decoupled presentation rendering package (``DeckPayload -> DeckRenderer``)."""

from exodus.render.base import DeckRenderer, RenderResult
from exodus.render.charts import build_chart_notes_text, render_combo_bar_line_chart
from exodus.render.fonts import (
    FontUnavailableError,
    configure_matplotlib_fonts,
    resolve_pptx_font,
)
from exodus.render.pptx_renderer import PptxRenderer

__all__ = [
    "DeckRenderer",
    "FontUnavailableError",
    "PptxRenderer",
    "RenderResult",
    "build_chart_notes_text",
    "configure_matplotlib_fonts",
    "render_combo_bar_line_chart",
    "resolve_pptx_font",
]
