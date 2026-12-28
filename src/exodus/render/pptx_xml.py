"""Low-level OOXML helpers for PowerPoint and LibreOffice Impress rendering fidelity."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from lxml import etree
from pptx.oxml.ns import qn
from pptx.util import Inches

_EMU_PER_PT = 12_700
_BORDER_TAGS: tuple[str, ...] = ("a:lnL", "a:lnR", "a:lnT", "a:lnB")
_DRAWINGML_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_CHART_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"


def _normalize_hex(color_hex: str) -> str:
    cleaned = color_hex.strip().lstrip("#").upper()
    if len(cleaned) != 6 or any(ch not in "0123456789ABCDEF" for ch in cleaned):
        raise ValueError(f"Expected #RRGGBB hex color, got {color_hex!r}")
    return cleaned


def set_cell_borders(
    cell: Any,
    color_hex: str,
    width_pt: float = 0.75,
) -> None:
    """Write explicit ``a:lnL``, ``a:lnR``, ``a:lnT``, ``a:lnB`` XML borders on a table cell.

    Inserts border elements at the start of ``<a:tcPr>`` (before fill elements) to
    preserve ECMA-376 child ordering for both PowerPoint and LibreOffice Impress.
    """
    rgb = _normalize_hex(color_hex)
    width_emu = str(max(1, int(round(width_pt * _EMU_PER_PT))))
    tc_pr = cell._tc.get_or_add_tcPr()

    for tag in _BORDER_TAGS:
        existing = tc_pr.find(qn(tag))
        if existing is not None:
            tc_pr.remove(existing)

    for idx, tag in enumerate(_BORDER_TAGS):
        ln = etree.Element(
            qn(tag),
            w=width_emu,
            cap="flat",
            cmpd="sng",
            algn="ctr",
        )
        solid_fill = etree.SubElement(ln, qn("a:solidFill"))
        etree.SubElement(solid_fill, qn("a:srgbClr"), val=rgb)
        etree.SubElement(ln, qn("a:prstDash"), val="solid")
        tc_pr.insert(idx, ln)


def set_cell_margins(
    cell: Any,
    left_in: float = 0.08,
    right_in: float = 0.08,
    top_in: float = 0.05,
    bottom_in: float = 0.05,
) -> None:
    """Set uniform cell padding in inches so table text never collides with borders."""
    cell.margin_left = Inches(left_in)
    cell.margin_right = Inches(right_in)
    cell.margin_top = Inches(top_in)
    cell.margin_bottom = Inches(bottom_in)


def populate_chart_caches(
    chart: Any,
    categories: Sequence[str],
    series_name: str,
    values: Sequence[float | None],
    num_format: str,
) -> None:
    """Explicitly populate ``c:strCache`` and ``c:numCache`` on a single-series bar chart.

    Ensures viewers that do not recalculate from the embedded Excel workbook
    (LibreOffice Impress, Keynote, Google Slides import) render exact bars and labels.
    """
    if len(categories) != len(values):
        raise ValueError(f"categories length ({len(categories)}) != values length ({len(values)})")

    chart_space = chart._chartSpace
    ser = chart_space.find(f".//{{{_CHART_NS}}}barChart/{{{_CHART_NS}}}ser")
    if ser is None:
        raise ValueError("Expected a <c:barChart>/<c:ser> element in native chart XML")

    # 1. Series title string cache (c:tx/c:strRef/c:strCache)
    tx = ser.find(qn("c:tx"))
    if tx is None:
        tx = etree.SubElement(ser, qn("c:tx"))
    str_ref_tx = tx.find(qn("c:strRef"))
    if str_ref_tx is None:
        str_ref_tx = etree.SubElement(tx, qn("c:strRef"))
        f_el = etree.SubElement(str_ref_tx, qn("c:f"))
        f_el.text = "Sheet1!$B$1"
    old_tx_cache = str_ref_tx.find(qn("c:strCache"))
    if old_tx_cache is not None:
        str_ref_tx.remove(old_tx_cache)
    tx_cache = etree.SubElement(str_ref_tx, qn("c:strCache"))
    etree.SubElement(tx_cache, qn("c:ptCount"), val="1")
    tx_pt = etree.SubElement(tx_cache, qn("c:pt"), idx="0")
    tx_v = etree.SubElement(tx_pt, qn("c:v"))
    tx_v.text = series_name

    # 2. Category string cache (c:cat/c:strRef/c:strCache)
    cat = ser.find(qn("c:cat"))
    if cat is None:
        cat = etree.SubElement(ser, qn("c:cat"))
    str_ref_cat = cat.find(qn("c:strRef"))
    if str_ref_cat is None:
        str_ref_cat = etree.SubElement(cat, qn("c:strRef"))
        f_el = etree.SubElement(str_ref_cat, qn("c:f"))
        f_el.text = f"Sheet1!$A$2:$A${len(categories) + 1}"
    old_cat_cache = str_ref_cat.find(qn("c:strCache"))
    if old_cat_cache is not None:
        str_ref_cat.remove(old_cat_cache)
    cat_cache = etree.SubElement(str_ref_cat, qn("c:strCache"))
    etree.SubElement(cat_cache, qn("c:ptCount"), val=str(len(categories)))
    for idx, label in enumerate(categories):
        pt = etree.SubElement(cat_cache, qn("c:pt"), idx=str(idx))
        v = etree.SubElement(pt, qn("c:v"))
        v.text = str(label)

    # 3. Numeric value cache (c:val/c:numRef/c:numCache)
    val = ser.find(qn("c:val"))
    if val is None:
        val = etree.SubElement(ser, qn("c:val"))
    num_ref = val.find(qn("c:numRef"))
    if num_ref is None:
        num_ref = etree.SubElement(val, qn("c:numRef"))
        f_el = etree.SubElement(num_ref, qn("c:f"))
        f_el.text = f"Sheet1!$B$2:$B${len(values) + 1}"
    old_num_cache = num_ref.find(qn("c:numCache"))
    if old_num_cache is not None:
        num_ref.remove(old_num_cache)
    num_cache = etree.SubElement(num_ref, qn("c:numCache"))
    fmt_code = etree.SubElement(num_cache, qn("c:formatCode"))
    fmt_code.text = num_format
    etree.SubElement(num_cache, qn("c:ptCount"), val=str(len(values)))
    for idx, number in enumerate(values):
        if number is None:
            continue
        pt = etree.SubElement(num_cache, qn("c:pt"), idx=str(idx))
        v = etree.SubElement(pt, qn("c:v"))
        v.text = f"{float(number):g}"


def set_chart_default_font(chart: Any, font_name: str, size_pt: float = 10.0) -> None:
    """Set default chart typeface and point size on ``c:chartSpace/c:txPr``."""
    chart_space = chart._chartSpace
    tx_pr = chart_space.find(qn("c:txPr"))
    if tx_pr is None:
        tx_pr = etree.SubElement(chart_space, qn("c:txPr"))
        etree.SubElement(tx_pr, qn("a:bodyPr"))
        etree.SubElement(tx_pr, qn("a:lstStyle"))
    p = tx_pr.find(qn("a:p"))
    if p is None:
        p = etree.SubElement(tx_pr, qn("a:p"))
    p_pr = p.find(qn("a:pPr"))
    if p_pr is None:
        p_pr = etree.SubElement(p, qn("a:pPr"))
    def_rpr = p_pr.find(qn("a:defRPr"))
    if def_rpr is None:
        def_rpr = etree.SubElement(p_pr, qn("a:defRPr"))
    def_rpr.set("sz", str(int(round(size_pt * 100))))
    latin = def_rpr.find(qn("a:latin"))
    if latin is None:
        latin = etree.SubElement(def_rpr, qn("a:latin"))
    latin.set("typeface", font_name)


def set_shape_alt_text(shape: Any, alt_text: str) -> None:
    """Set accessibility description (``descr``) on a shape's ``cNvPr`` element."""
    matches = shape._element.xpath(".//*[local-name()='cNvPr']")
    if not matches:
        raise ValueError("Unable to locate cNvPr element on shape for alt text")
    matches[0].set("descr", alt_text)


def set_slide_notes(slide: Any, notes_text: str) -> None:
    """Write structured speaker notes text to ``slide``."""
    notes_slide = slide.notes_slide
    text_frame = notes_slide.notes_text_frame
    text_frame.clear()
    lines = notes_text.splitlines()
    if not lines:
        return
    text_frame.paragraphs[0].text = lines[0]
    for line in lines[1:]:
        p = text_frame.add_paragraph()
        p.text = line


def set_axis_gridlines_color(axis: Any, color_hex: str, width_pt: float = 0.5) -> None:
    """Style major gridlines on a native chart axis with explicit RGB color."""
    rgb = _normalize_hex(color_hex)
    width_emu = str(max(1, int(round(width_pt * _EMU_PER_PT))))
    ax_el = axis._element
    grid = ax_el.find(qn("c:majorGridlines"))
    if grid is None:
        grid = etree.SubElement(ax_el, qn("c:majorGridlines"))
    sp_pr = grid.find(qn("c:spPr"))
    if sp_pr is None:
        sp_pr = etree.SubElement(grid, qn("c:spPr"))
    old_ln = sp_pr.find(f"{{{_DRAWINGML_NS}}}ln")
    if old_ln is not None:
        sp_pr.remove(old_ln)
    ln = etree.SubElement(sp_pr, qn("a:ln"), w=width_emu)
    solid_fill = etree.SubElement(ln, qn("a:solidFill"))
    etree.SubElement(solid_fill, qn("a:srgbClr"), val=rgb)
