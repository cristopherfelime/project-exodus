"""Pillow-based visual QA assertions for rendered slide PNGs and PDF font audits."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageStat, UnidentifiedImageError
from pydantic import BaseModel, ConfigDict

_DEFAULT_BG_RGB = (255, 255, 255)
_BG_CHANNEL_TOLERANCE = 12


class VisualQaError(AssertionError):
    """Raised by :func:`assert_visual_qa_passed` when one or more QA checks fail."""


class SlideCheckResult(BaseModel):
    """Visual QA metrics and pass/fail status for a single rendered slide PNG."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    path: Path
    width: int
    height: int
    non_bg_ratio: float
    stddev: float
    passed: bool
    errors: list[str]


class VisualQaReport(BaseModel):
    """Aggregated visual QA report for a full deck render."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    passed: bool
    slide_count: int
    slides: list[SlideCheckResult]
    fonts_checked: list[str]
    errors: list[str]


def _estimate_background_rgb(arr: np.ndarray) -> tuple[int, int, int]:
    """Return the dominant corner RGB tuple, defaulting to white on a tie."""
    height, width, _ = arr.shape
    corners = [
        tuple(int(c) for c in arr[0, 0]),
        tuple(int(c) for c in arr[0, width - 1]),
        tuple(int(c) for c in arr[height - 1, 0]),
        tuple(int(c) for c in arr[height - 1, width - 1]),
    ]
    counts = Counter(corners)
    top_color, top_count = counts.most_common(1)[0]
    if top_count == 1:
        return _DEFAULT_BG_RGB
    return top_color


def _check_single_slide(
    png_path: Path,
    *,
    expected_width: int,
    expected_height: int,
    dim_tolerance_px: int,
    min_non_bg_ratio: float,
    min_stddev: float,
) -> SlideCheckResult:
    errors: list[str] = []
    if not png_path.is_file():
        return SlideCheckResult(
            path=png_path,
            width=0,
            height=0,
            non_bg_ratio=0.0,
            stddev=0.0,
            passed=False,
            errors=[f"{png_path.name}: file not found"],
        )

    try:
        with Image.open(png_path) as raw_img:
            rgb = raw_img.convert("RGB")
            width, height = rgb.size
            arr = np.asarray(rgb, dtype=np.int16)
            bg_rgb = np.array(_estimate_background_rgb(arr), dtype=np.int16)
            non_bg_mask = np.any(np.abs(arr - bg_rgb) > _BG_CHANNEL_TOLERANCE, axis=2)
            non_bg_ratio = float(non_bg_mask.mean()) if non_bg_mask.size else 0.0
            stddev = float(ImageStat.Stat(rgb.convert("L")).stddev[0])
    except (OSError, UnidentifiedImageError) as exc:
        return SlideCheckResult(
            path=png_path,
            width=0,
            height=0,
            non_bg_ratio=0.0,
            stddev=0.0,
            passed=False,
            errors=[f"{png_path.name}: unable to read image ({exc})"],
        )

    if (
        abs(width - expected_width) > dim_tolerance_px
        or abs(height - expected_height) > dim_tolerance_px
    ):
        errors.append(
            f"{png_path.name}: dimensions {width}x{height} outside "
            f"{expected_width}x{expected_height} (+-{dim_tolerance_px}px)"
        )

    if non_bg_ratio < min_non_bg_ratio:
        errors.append(
            f"{png_path.name}: appears blank (non_bg_ratio={non_bg_ratio:.4f} < {min_non_bg_ratio})"
        )

    if stddev < min_stddev:
        errors.append(
            f"{png_path.name}: low visual variance (stddev={stddev:.2f} < {min_stddev:.2f})"
        )

    return SlideCheckResult(
        path=png_path,
        width=width,
        height=height,
        non_bg_ratio=non_bg_ratio,
        stddev=stddev,
        passed=not errors,
        errors=errors,
    )


def verify_slide_pngs(
    png_paths: list[Path],
    *,
    expected_count: int = 8,
    expected_width: int = 2000,
    expected_height: int = 1125,
    dim_tolerance_px: int = 4,
    min_non_bg_ratio: float = 0.015,
    min_stddev: float = 5.0,
    fonts_detected: list[str] | None = None,
    require_carlito: bool = False,
) -> VisualQaReport:
    """Validate rendered slide PNG count, resolution, non-blankness, and PDF fonts."""
    report_errors: list[str] = []
    if len(png_paths) != expected_count:
        report_errors.append(f"Expected {expected_count} slide PNGs, found {len(png_paths)}")

    slides: list[SlideCheckResult] = []
    for raw_path in png_paths:
        result = _check_single_slide(
            Path(raw_path),
            expected_width=expected_width,
            expected_height=expected_height,
            dim_tolerance_px=dim_tolerance_px,
            min_non_bg_ratio=min_non_bg_ratio,
            min_stddev=min_stddev,
        )
        slides.append(result)
        report_errors.extend(result.errors)

    fonts_checked = list(fonts_detected) if fonts_detected is not None else []
    if require_carlito and fonts_detected is not None:
        has_carlito = any("carlito" in font.lower() for font in fonts_detected)
        if not has_carlito:
            detected_label = ", ".join(fonts_detected) if fonts_detected else "none"
            report_errors.append(
                f"Expected embedded font matching 'Carlito', detected: {detected_label}"
            )

    return VisualQaReport(
        passed=not report_errors,
        slide_count=len(png_paths),
        slides=slides,
        fonts_checked=fonts_checked,
        errors=report_errors,
    )


def assert_visual_qa_passed(report: VisualQaReport) -> None:
    """Raise :class:`VisualQaError` if ``report.passed`` is ``False``."""
    if not report.passed:
        bullet_list = "\n".join(f"  - {err}" for err in report.errors)
        raise VisualQaError(f"Visual QA failed with {len(report.errors)} error(s):\n{bullet_list}")
