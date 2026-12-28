"""Cross-platform font stack resolution for python-pptx and Matplotlib."""

from __future__ import annotations

import logging
from collections.abc import Sequence

import matplotlib
from matplotlib import font_manager

logger = logging.getLogger(__name__)

REQUIRED_METRIC_FONTS: tuple[str, ...] = ("Carlito", "Liberation Sans")
DEFAULT_FONT_FALLBACKS: tuple[str, ...] = (
    "Carlito",
    "Liberation Sans",
    "Inter",
    "DejaVu Sans",
)


class FontUnavailableError(RuntimeError):
    """Raised in strict mode when neither Carlito nor Liberation Sans is installed."""


def resolve_pptx_font(font_stack: Sequence[str] | None) -> str:
    """Return the primary typeface name written to PPTX text runs."""
    if font_stack:
        for candidate in font_stack:
            cleaned = candidate.strip()
            if cleaned:
                return cleaned
    return "Carlito"


_CACHE_REFRESHED = False


def available_matplotlib_fonts() -> set[str]:
    """Return the set of TrueType font family names registered with Matplotlib.

    Automatically rebuilds Matplotlib's font cache once per process if metric-compatible
    fonts are missing, so freshly installed system packages (``fonts-crosextra-carlito``)
    are discovered without manual cache deletion.
    """
    global _CACHE_REFRESHED
    names = {entry.name for entry in font_manager.fontManager.ttflist}
    if not _CACHE_REFRESHED and not any(f in names for f in REQUIRED_METRIC_FONTS):
        _CACHE_REFRESHED = True
        try:
            font_manager.fontManager = font_manager._load_fontmanager(try_read_cache=False)
            names = {entry.name for entry in font_manager.fontManager.ttflist}
        except Exception:  # pragma: no cover - defensive fallback
            logger.debug("Matplotlib font cache refresh skipped.", exc_info=True)
    return names


def _deduplicate_stack(font_stack: Sequence[str] | None) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    candidates = [*(font_stack or ()), *DEFAULT_FONT_FALLBACKS]
    for name in candidates:
        cleaned = name.strip()
        if cleaned and cleaned not in seen:
            ordered.append(cleaned)
            seen.add(cleaned)
    return ordered


def configure_matplotlib_fonts(
    font_stack: Sequence[str] | None,
    *,
    strict: bool = False,
) -> str:
    """Configure Matplotlib sans-serif font stack and return the active installed family.

    Parameters
    ----------
    font_stack:
        Ordered typeface preferences from ``payload.brand.font_stack``.
    strict:
        When ``True``, raises :class:`FontUnavailableError` if neither ``Carlito`` nor
        ``Liberation Sans`` is installed (used in CI visual QA). When ``False``, falls
        back cleanly to the first installed font in the stack (e.g. ``DejaVu Sans``)
        with a warning.
    """
    ordered = _deduplicate_stack(font_stack)
    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["font.sans-serif"] = ordered
    matplotlib.rcParams["axes.unicode_minus"] = False

    installed = available_matplotlib_fonts()
    has_metric_font = any(font in installed for font in REQUIRED_METRIC_FONTS)

    if strict and not has_metric_font:
        raise FontUnavailableError(
            "Neither 'Carlito' nor 'Liberation Sans' is installed for Matplotlib rendering. "
            "Install system packages 'fonts-crosextra-carlito' and 'fonts-liberation'."
        )

    resolved = next((font for font in ordered if font in installed), "DejaVu Sans")
    if not has_metric_font:
        logger.warning(
            "Metric-compatible fonts (%s) are not installed; Matplotlib falling back to '%s'.",
            ", ".join(REQUIRED_METRIC_FONTS),
            resolved,
        )
    return resolved
