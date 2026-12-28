"""Isolated headless LibreOffice PPTX-to-PDF-to-PNG conversion helpers."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

APT_INSTALL_CMD = (
    "sudo apt-get install -y "
    "fonts-crosextra-carlito fonts-liberation fonts-inter libreoffice-impress poppler-utils"
)

_DEFAULT_LIBREOFFICE_PATH = Path("/usr/bin/libreoffice")
_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")
_TRAILING_INT_RE = re.compile(r"(\d+)$")
_SEPARATOR_RE = re.compile(r"^-{3,}")


class QaConversionError(RuntimeError):
    """Raised when headless LibreOffice or Poppler visual QA conversion fails."""


class QaBinaryNotFoundError(QaConversionError):
    """Raised when a required LibreOffice or Poppler executable is not installed."""


class QaExportResult(BaseModel):
    """Metadata and output paths returned by :func:`export_pptx_to_pngs`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pptx_path: Path
    pdf_path: Path | None
    png_paths: list[Path]
    profile_dir: Path
    fonts_detected: list[str]


def _is_executable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def find_libreoffice_binary() -> str:
    """Resolve the LibreOffice binary path or raise :class:`QaBinaryNotFoundError`."""
    if _is_executable_file(_DEFAULT_LIBREOFFICE_PATH):
        return str(_DEFAULT_LIBREOFFICE_PATH)

    for candidate in ("libreoffice", "soffice"):
        resolved = shutil.which(candidate)
        if resolved:
            return resolved

    raise QaBinaryNotFoundError(
        "LibreOffice binary not found (checked /usr/bin/libreoffice, libreoffice, soffice). "
        f"Install on Ubuntu/WSL with: {APT_INSTALL_CMD}"
    )


def find_poppler_binary(name: str) -> str:
    """Resolve a Poppler CLI binary (e.g. ``pdftoppm``, ``pdfinfo``, ``pdffonts``)."""
    resolved = shutil.which(name)
    if resolved:
        return resolved

    raise QaBinaryNotFoundError(
        f"Poppler binary '{name}' not found on PATH. Install on Ubuntu/WSL with: {APT_INSTALL_CMD}"
    )


def parse_pdffonts_output(stdout: str) -> list[str]:
    """Parse unique font names from ``pdffonts`` stdout, stripping subset prefixes."""
    lines = stdout.splitlines()
    separator_idx: int | None = None
    for idx, line in enumerate(lines):
        if _SEPARATOR_RE.match(line.strip()):
            separator_idx = idx
            break

    if separator_idx is None:
        return []

    seen: set[str] = set()
    fonts: list[str] = []
    for line in lines[separator_idx + 1 :]:
        stripped = line.strip()
        if not stripped:
            continue
        raw_name = stripped.split()[0]
        if raw_name == "[none]":
            continue
        clean_name = _SUBSET_PREFIX_RE.sub("", raw_name)
        if clean_name and clean_name not in seen:
            seen.add(clean_name)
            fonts.append(clean_name)

    return fonts


def _page_sort_key(path: Path) -> tuple[int, str]:
    match = _TRAILING_INT_RE.search(path.stem)
    page_num = int(match.group(1)) if match else 0
    return page_num, path.name


def _format_cmd_failure(label: str, cmd: list[str], proc: subprocess.CompletedProcess[str]) -> str:
    stderr = (proc.stderr or "").strip()
    stdout = (proc.stdout or "").strip()
    detail = stderr or stdout or "no output"
    return f"{label} failed (exit {proc.returncode}) for {' '.join(cmd)}: {detail}"


def export_pptx_to_pngs(
    pptx_path: Path,
    out_dir: Path,
    *,
    dpi: int = 150,
    keep_pdf: bool = False,
    timeout_s: int = 120,
    runner: Callable[..., Any] = subprocess.run,
) -> QaExportResult:
    """Convert ``pptx_path`` to PNG slides via isolated headless LibreOffice and ``pdftoppm``.

    Always passes a unique ephemeral ``-env:UserInstallation=file:///tmp/lo-<uuid>`` profile
    directory and removes the profile (and temporary PDF unless ``keep_pdf=True``) in ``finally``.
    """
    pptx_file = Path(pptx_path)
    output_dir = Path(out_dir)

    if not pptx_file.is_file():
        raise FileNotFoundError(f"PPTX file not found: {pptx_file}")
    if dpi <= 0:
        raise ValueError(f"dpi must be positive, got {dpi}")
    if timeout_s <= 0:
        raise ValueError(f"timeout_s must be positive, got {timeout_s}")

    lo_bin = find_libreoffice_binary()
    pdftoppm_bin = find_poppler_binary("pdftoppm")
    try:
        pdffonts_bin: str | None = find_poppler_binary("pdffonts")
    except QaBinaryNotFoundError:
        pdffonts_bin = None

    output_dir.mkdir(parents=True, exist_ok=True)
    for stale_png in output_dir.glob("slide-*.png"):
        stale_png.unlink()

    profile_dir = Path(tempfile.gettempdir()) / f"lo-{uuid.uuid4().hex}"
    profile_dir.mkdir(parents=True, exist_ok=False)

    tmp_pdf_dir: Path | None = None
    if keep_pdf:
        work_dir = output_dir
    else:
        tmp_pdf_dir = Path(tempfile.mkdtemp(prefix="lo-pdf-"))
        work_dir = tmp_pdf_dir

    pdf_path = work_dir / f"{pptx_file.stem}.pdf"
    fonts_detected: list[str] = []

    try:
        lo_cmd = [
            lo_bin,
            "--headless",
            "--norestore",
            f"-env:UserInstallation=file://{profile_dir.as_posix()}",
            "--convert-to",
            "pdf",
            "--outdir",
            str(work_dir),
            str(pptx_file),
        ]
        try:
            lo_proc = runner(
                lo_cmd,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=timeout_s,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise QaConversionError(f"LibreOffice conversion failed: {exc}") from exc

        if lo_proc.returncode != 0:
            raise QaConversionError(_format_cmd_failure("LibreOffice conversion", lo_cmd, lo_proc))

        if not pdf_path.is_file():
            raise QaConversionError(
                f"LibreOffice exited cleanly but expected PDF was not created: {pdf_path}"
            )

        ppm_prefix = output_dir / "slide"
        ppm_cmd = [
            pdftoppm_bin,
            "-png",
            "-r",
            str(dpi),
            str(pdf_path),
            str(ppm_prefix),
        ]
        try:
            ppm_proc = runner(
                ppm_cmd,
                capture_output=True,
                text=True,
                check=False,
                shell=False,
                timeout=timeout_s,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise QaConversionError(f"pdftoppm rasterization failed: {exc}") from exc

        if ppm_proc.returncode != 0:
            raise QaConversionError(
                _format_cmd_failure("pdftoppm rasterization", ppm_cmd, ppm_proc)
            )

        png_paths = sorted(output_dir.glob("slide-*.png"), key=_page_sort_key)
        if not png_paths:
            raise QaConversionError(
                f"pdftoppm exited cleanly but produced no slide-*.png files in {output_dir}"
            )

        if pdffonts_bin is not None:
            fonts_cmd = [pdffonts_bin, str(pdf_path)]
            try:
                fonts_proc = runner(
                    fonts_cmd,
                    capture_output=True,
                    text=True,
                    check=False,
                    shell=False,
                    timeout=timeout_s,
                )
            except (subprocess.TimeoutExpired, OSError):
                fonts_detected = []
            else:
                if fonts_proc.returncode == 0 and isinstance(fonts_proc.stdout, str):
                    fonts_detected = parse_pdffonts_output(fonts_proc.stdout)

        return QaExportResult(
            pptx_path=pptx_file,
            pdf_path=pdf_path if keep_pdf else None,
            png_paths=png_paths,
            profile_dir=profile_dir,
            fonts_detected=fonts_detected,
        )
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)
        if tmp_pdf_dir is not None:
            shutil.rmtree(tmp_pdf_dir, ignore_errors=True)
