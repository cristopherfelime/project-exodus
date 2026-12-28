"""Isolated headless LibreOffice visual QA and slide PNG verification utilities."""

from exodus.qa.libreoffice import (
    APT_INSTALL_CMD,
    QaBinaryNotFoundError,
    QaConversionError,
    QaExportResult,
    export_pptx_to_pngs,
    find_libreoffice_binary,
    find_poppler_binary,
    parse_pdffonts_output,
)
from exodus.qa.png_checks import (
    SlideCheckResult,
    VisualQaError,
    VisualQaReport,
    assert_visual_qa_passed,
    verify_slide_pngs,
)

__all__ = [
    "APT_INSTALL_CMD",
    "QaBinaryNotFoundError",
    "QaConversionError",
    "QaExportResult",
    "SlideCheckResult",
    "VisualQaError",
    "VisualQaReport",
    "assert_visual_qa_passed",
    "export_pptx_to_pngs",
    "find_libreoffice_binary",
    "find_poppler_binary",
    "parse_pdffonts_output",
    "verify_slide_pngs",
]
