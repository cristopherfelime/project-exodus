"""Hybrid python-pptx + 300-DPI Matplotlib executive deck renderer.

Consumes only :mod:`exodus.payload.models` and :mod:`exodus.payload.formatting`
plus optional logo assets. Zero warehouse/DuckDB/dbt dependencies.
"""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

from exodus.payload.formatting import (
    format_by_spec,
    format_currency,
    format_mom_delta,
    format_percent,
)
from exodus.payload.models import (
    ActionPlanDqSlide,
    ChannelMatrixSlide,
    DeckPayload,
    DqCheck,
    ExecutiveSummarySlide,
    FinancialHealthSlide,
    GoogleDeepDiveSlide,
    KpiValue,
    MetaDeepDiveSlide,
    ProductRefundHealthSlide,
    TableBlock,
    TitleSlide,
)
from exodus.render.base import RenderResult
from exodus.render.charts import build_chart_notes_text, render_combo_bar_line_chart
from exodus.render.fonts import resolve_pptx_font
from exodus.render.pptx_xml import (
    populate_chart_caches,
    set_axis_gridlines_color,
    set_cell_borders,
    set_cell_margins,
    set_chart_default_font,
    set_shape_alt_text,
    set_slide_notes,
)

# Exact 16:9 widescreen dimensions per DATA_CONTRACTS.md Sec 6.1
SLIDE_WIDTH_EMU = 12_192_000  # 13.3333... in (2000 px at 150 DPI)
SLIDE_HEIGHT_EMU = 6_858_000  # 7.5 in (1125 px at 150 DPI)

_SURFACE_CARD = "#F8FAFC"
_BORDER_SUBTLE = "#E2E8F0"
_BORDER_TABLE = "#CBD5E1"
_WHITE = "#FFFFFF"
_SUPPORTED_RASTER_EXTS = {".png", ".jpg", ".jpeg"}


def _rgb(hex_color: str) -> RGBColor:
    cleaned = hex_color.strip().lstrip("#")
    return RGBColor(int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


def _tint_hex(hex_color: str, white_ratio: float = 0.88) -> str:
    cleaned = hex_color.strip().lstrip("#")
    r, g, b = int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)
    tr = int(round(r + (255 - r) * white_ratio))
    tg = int(round(g + (255 - g) * white_ratio))
    tb = int(round(b + (255 - b) * white_ratio))
    return f"#{tr:02X}{tg:02X}{tb:02X}"


def _ink_hex(hex_color: str) -> str:
    """Darken high-luminance brand colors (e.g. bright amber) for crisp text/pill contrast."""
    cleaned = hex_color.strip().lstrip("#")
    r, g, b = int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
    if luminance > 0.55:
        scale = 0.68
        return f"#{int(round(r * scale)):02X}{int(round(g * scale)):02X}{int(round(b * scale)):02X}"
    return f"#{cleaned.upper()}"


def _rag_hex(rag: str, colors: dict[str, str]) -> str:
    mapping = {
        "green": colors["rag_green"],
        "amber": colors["rag_amber"],
        "red": colors["rag_red"],
        "pass": colors["rag_green"],
        "warn": colors["rag_amber"],
        "error": colors["rag_red"],
        "fail": colors["rag_red"],
        "info": colors["accent"],
    }
    return mapping.get(rag.lower(), colors["muted"])


def _align_enum(align: str) -> PP_ALIGN:
    if align == "right":
        return PP_ALIGN.RIGHT
    if align == "center":
        return PP_ALIGN.CENTER
    return PP_ALIGN.LEFT


class PptxRenderer:
    """Renders a validated :class:`DeckPayload` v1.x into an 8-slide editable ``.pptx``."""

    format: ClassVar[str] = "pptx"

    def __init__(self, *, strict_fonts: bool = False) -> None:
        self._strict_fonts = strict_fonts

    def render(
        self,
        payload: DeckPayload,
        output_path: Path,
        *,
        assets_dir: Path | None = None,
    ) -> RenderResult:
        """Render ``payload`` to ``output_path`` and return a :class:`RenderResult`."""
        version = str(getattr(payload, "schema_version", ""))
        if not version.startswith("1."):
            raise ValueError(
                f"Unsupported DeckPayload schema_version {version!r}; PptxRenderer supports 1.x"
            )

        font_name = resolve_pptx_font(payload.brand.font_stack)
        colors = payload.brand.colors
        footnotes_map = {fn.footnote_id: fn.text for fn in payload.footnotes}
        chart_assets: list[str] = []

        prs = Presentation()
        prs.slide_width = Emu(SLIDE_WIDTH_EMU)
        prs.slide_height = Emu(SLIDE_HEIGHT_EMU)
        blank_layout = prs.slide_layouts[6]

        for slide_model in payload.slides:
            slide = prs.slides.add_slide(blank_layout)
            self._set_slide_background(slide, colors["background"])

            if isinstance(slide_model, TitleSlide):
                self._render_slide1_title(slide, slide_model, payload, font_name, assets_dir)
            elif isinstance(slide_model, ExecutiveSummarySlide):
                self._render_slide2_executive_summary(slide, slide_model, payload, font_name)
            elif isinstance(slide_model, FinancialHealthSlide):
                asset = self._render_slide3_financial_health(
                    slide, slide_model, payload, font_name, footnotes_map
                )
                chart_assets.append(asset)
            elif isinstance(slide_model, ChannelMatrixSlide):
                self._render_slide4_channel_matrix(
                    slide, slide_model, payload, font_name, footnotes_map
                )
            elif isinstance(slide_model, MetaDeepDiveSlide):
                asset = self._render_slide5_meta_deep_dive(
                    slide, slide_model, payload, font_name, footnotes_map
                )
                chart_assets.append(asset)
            elif isinstance(slide_model, GoogleDeepDiveSlide):
                self._render_slide6_google_deep_dive(
                    slide, slide_model, payload, font_name, footnotes_map
                )
            elif isinstance(slide_model, ProductRefundHealthSlide):
                self._render_slide7_product_refund_health(
                    slide, slide_model, payload, font_name, footnotes_map
                )
            elif isinstance(slide_model, ActionPlanDqSlide):
                self._render_slide8_action_plan_dq(
                    slide, slide_model, payload, font_name, footnotes_map
                )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        prs.save(str(output_path))
        return RenderResult(
            output_path=output_path,
            format=self.format,
            slide_count=len(prs.slides),
            chart_assets=chart_assets,
            font_used=font_name,
        )

    # ------------------------------------------------------------------
    # Shared slide chrome & primitive builders
    # ------------------------------------------------------------------

    @staticmethod
    def _set_slide_background(slide: Any, hex_color: str) -> None:
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = _rgb(hex_color)

    @staticmethod
    def _add_rect(
        slide: Any,
        left: float,
        top: float,
        width: float,
        height: float,
        *,
        fill_hex: str | None = None,
        line_hex: str | None = None,
        line_pt: float = 0.75,
        rounded: bool = False,
        radius_adj: float = 0.06,
    ) -> Any:
        shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
        shape = slide.shapes.add_shape(
            shape_type,
            Inches(left),
            Inches(top),
            Inches(width),
            Inches(height),
        )
        if rounded and len(shape.adjustments) > 0:
            shape.adjustments[0] = radius_adj
        if fill_hex is not None:
            shape.fill.solid()
            shape.fill.fore_color.rgb = _rgb(fill_hex)
        else:
            shape.fill.background()
        if line_hex is not None:
            shape.line.color.rgb = _rgb(line_hex)
            shape.line.width = Pt(line_pt)
        else:
            shape.line.fill.background()
        return shape

    @staticmethod
    def _add_textbox(
        slide: Any,
        left: float,
        top: float,
        width: float,
        height: float,
        text: str,
        *,
        font_name: str,
        size_pt: float,
        color_hex: str,
        bold: bool = False,
        align: PP_ALIGN = PP_ALIGN.LEFT,
        valign: MSO_ANCHOR = MSO_ANCHOR.TOP,
        line_spacing: float | None = None,
    ) -> Any:
        tb = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(width), Inches(height))
        tf = tb.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = valign
        tf.margin_left = Inches(0.02)
        tf.margin_right = Inches(0.02)
        tf.margin_top = Inches(0.01)
        tf.margin_bottom = Inches(0.01)
        p = tf.paragraphs[0]
        p.alignment = align
        if line_spacing is not None:
            p.line_spacing = line_spacing
        run = p.add_run()
        run.text = text
        run.font.name = font_name
        run.font.size = Pt(size_pt)
        run.font.bold = bold
        run.font.color.rgb = _rgb(color_hex)
        return tb

    def _add_header(
        self,
        slide: Any,
        *,
        title: str,
        takeaway: str | None,
        payload: DeckPayload,
        font_name: str,
        show_takeaway: bool = True,
    ) -> None:
        colors = payload.brand.colors
        self._add_textbox(
            slide,
            0.50,
            0.34,
            8.70,
            0.56,
            title,
            font_name=font_name,
            size_pt=24,
            color_hex=colors["primary"],
            bold=True,
            valign=MSO_ANCHOR.MIDDLE,
        )

        right_label = f"{payload.report_period.label}  |  {payload.brand.client_name}"
        self._add_textbox(
            slide,
            9.20,
            0.40,
            3.633,
            0.32,
            right_label,
            font_name=font_name,
            size_pt=10,
            color_hex=colors["muted"],
            align=PP_ALIGN.RIGHT,
            valign=MSO_ANCHOR.MIDDLE,
        )

        if payload.data_quality.scorecard.overall_status == "error":
            self._add_textbox(
                slide,
                9.20,
                0.70,
                3.633,
                0.24,
                "DRAFT - DATA QUALITY ERRORS",
                font_name=font_name,
                size_pt=8.5,
                color_hex=colors["rag_red"],
                bold=True,
                align=PP_ALIGN.RIGHT,
            )

        # Crisp header separator line
        self._add_rect(slide, 0.50, 0.96, 12.333, 0.015, fill_hex=_BORDER_SUBTLE)

        if show_takeaway and takeaway:
            self._add_textbox(
                slide,
                0.50,
                1.04,
                12.333,
                0.44,
                takeaway,
                font_name=font_name,
                size_pt=13.5,
                color_hex=colors["text"],
                valign=MSO_ANCHOR.MIDDLE,
            )

    def _add_footnotes_and_footer(
        self,
        slide: Any,
        *,
        slide_number: int,
        footnote_ids: list[str],
        footnotes_map: dict[str, str],
        payload: DeckPayload,
        font_name: str,
    ) -> None:
        colors = payload.brand.colors
        notes = [footnotes_map[fid] for fid in footnote_ids if fid in footnotes_map]
        if notes:
            self._add_rect(slide, 0.50, 6.46, 12.333, 0.012, fill_hex=_BORDER_TABLE)
            combined = " ".join(notes)
            size_pt = 7.5 if len(combined) > 360 else 8.2
            self._add_textbox(
                slide,
                0.50,
                6.50,
                12.333,
                0.47,
                combined,
                font_name=font_name,
                size_pt=size_pt,
                color_hex=colors["muted"],
                line_spacing=1.05,
            )

        # Consistent footer at y=7.02"
        self._add_textbox(
            slide,
            0.50,
            7.02,
            5.40,
            0.24,
            payload.brand.footer_text,
            font_name=font_name,
            size_pt=8,
            color_hex=colors["muted"],
            align=PP_ALIGN.LEFT,
        )
        self._add_textbox(
            slide,
            5.40,
            7.02,
            2.533,
            0.24,
            payload.brand.client_name,
            font_name=font_name,
            size_pt=8,
            color_hex=colors["muted"],
            align=PP_ALIGN.CENTER,
        )
        self._add_textbox(
            slide,
            10.833,
            7.02,
            2.00,
            0.24,
            f"{slide_number} / 8",
            font_name=font_name,
            size_pt=8,
            color_hex=colors["muted"],
            align=PP_ALIGN.RIGHT,
        )

    def _add_pill(
        self,
        slide: Any,
        left: float,
        top: float,
        width: float,
        height: float,
        text: str,
        *,
        fill_hex: str,
        text_hex: str,
        font_name: str,
        size_pt: float = 8.5,
        border_hex: str | None = None,
    ) -> Any:
        pill = self._add_rect(
            slide,
            left,
            top,
            width,
            height,
            fill_hex=fill_hex,
            line_hex=border_hex,
            line_pt=0.75,
            rounded=True,
            radius_adj=0.45,
        )
        tf = pill.text_frame
        tf.word_wrap = False
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        tf.margin_left = Inches(0.04)
        tf.margin_right = Inches(0.04)
        tf.margin_top = Inches(0.01)
        tf.margin_bottom = Inches(0.01)
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        run = p.add_run()
        run.text = text
        run.font.name = font_name
        run.font.size = Pt(size_pt)
        run.font.bold = True
        run.font.color.rgb = _rgb(text_hex)
        return pill

    def _add_kpi_card(
        self,
        slide: Any,
        kpi: KpiValue,
        *,
        left: float,
        top: float,
        width: float,
        height: float,
        colors: dict[str, str],
        currency: str,
        font_name: str,
        compact: bool = False,
    ) -> None:
        accent_hex = _rag_hex(kpi.rag, colors) if kpi.rag != "none" else colors["primary"]
        self._add_rect(
            slide,
            left,
            top,
            width,
            height,
            fill_hex=_SURFACE_CARD,
            line_hex=_BORDER_SUBTLE,
            line_pt=0.75,
            rounded=True,
            radius_adj=0.05,
        )
        # Solid left accent bar
        self._add_rect(slide, left, top + 0.04, 0.075, height - 0.08, fill_hex=accent_hex)

        pad_x = left + 0.16
        inner_w = width - 0.24

        # Label & optional RAG pill
        pill_w = 0.68 if kpi.rag != "none" else 0.0
        label_w = inner_w - (pill_w + 0.06 if pill_w else 0.0)
        self._add_textbox(
            slide,
            pad_x,
            top + 0.10,
            label_w,
            0.26,
            kpi.label,
            font_name=font_name,
            size_pt=9.5 if compact else 10.5,
            color_hex=colors["muted"],
            bold=False,
        )
        if kpi.rag != "none":
            rag_color = _rag_hex(kpi.rag, colors)
            self._add_pill(
                slide,
                left + width - pill_w - 0.10,
                top + 0.09,
                pill_w,
                0.24,
                kpi.rag.upper(),
                fill_hex=_tint_hex(rag_color, 0.86),
                text_hex=_ink_hex(rag_color),
                border_hex=rag_color,
                font_name=font_name,
                size_pt=7.5 if compact else 8.0,
            )

        # Primary KPI value
        formatted_val = format_by_spec(
            kpi.value,
            unit=kpi.unit,
            excel_format=kpi.format,
            currency=currency,
        )
        self._add_textbox(
            slide,
            pad_x,
            top + (0.37 if compact else 0.40),
            inner_w,
            0.46,
            formatted_val,
            font_name=font_name,
            size_pt=21 if compact else 25,
            color_hex=colors["text"],
            bold=True,
            valign=MSO_ANCHOR.MIDDLE,
        )

        # Delta + optional target footer row
        delta_text = format_mom_delta(kpi.delta_pct)
        delta_hex = self._delta_color(kpi, colors)
        if kpi.target is not None:
            target_str = format_by_spec(
                kpi.target,
                unit=kpi.unit,
                excel_format=kpi.format,
                currency=currency,
            )
            bottom_y = top + height - 0.34
            self._add_textbox(
                slide,
                pad_x,
                bottom_y,
                inner_w * 0.54,
                0.25,
                delta_text,
                font_name=font_name,
                size_pt=8.5 if compact else 9.5,
                color_hex=delta_hex,
                bold=True,
            )
            self._add_textbox(
                slide,
                pad_x + inner_w * 0.52,
                bottom_y,
                inner_w * 0.48,
                0.25,
                f"Tgt: {target_str}",
                font_name=font_name,
                size_pt=8.5 if compact else 9.0,
                color_hex=colors["muted"],
                align=PP_ALIGN.RIGHT,
            )
        else:
            self._add_textbox(
                slide,
                pad_x,
                top + height - 0.34,
                inner_w,
                0.25,
                delta_text,
                font_name=font_name,
                size_pt=9.0 if compact else 9.5,
                color_hex=delta_hex,
                bold=True,
            )

    def _add_horizontal_kpi_card(
        self,
        slide: Any,
        kpi: KpiValue,
        *,
        left: float,
        top: float,
        width: float,
        height: float,
        colors: dict[str, str],
        currency: str,
        font_name: str,
    ) -> None:
        accent_hex = _rag_hex(kpi.rag, colors) if kpi.rag != "none" else colors["primary"]
        self._add_rect(
            slide,
            left,
            top,
            width,
            height,
            fill_hex=_SURFACE_CARD,
            line_hex=_BORDER_SUBTLE,
            line_pt=0.75,
            rounded=True,
            radius_adj=0.06,
        )
        self._add_rect(slide, left, top + 0.04, 0.075, height - 0.08, fill_hex=accent_hex)

        self._add_textbox(
            slide,
            left + 0.18,
            top + 0.12,
            width * 0.56,
            0.28,
            kpi.label,
            font_name=font_name,
            size_pt=10.5,
            color_hex=colors["muted"],
        )
        self._add_textbox(
            slide,
            left + 0.18,
            top + 0.44,
            width * 0.56,
            0.26,
            format_mom_delta(kpi.delta_pct),
            font_name=font_name,
            size_pt=9.5,
            color_hex=self._delta_color(kpi, colors),
            bold=True,
        )
        formatted_val = format_by_spec(
            kpi.value,
            unit=kpi.unit,
            excel_format=kpi.format,
            currency=currency,
        )
        self._add_textbox(
            slide,
            left + width * 0.54,
            top + 0.10,
            width * 0.42,
            height - 0.20,
            formatted_val,
            font_name=font_name,
            size_pt=22,
            color_hex=colors["text"],
            bold=True,
            align=PP_ALIGN.RIGHT,
            valign=MSO_ANCHOR.MIDDLE,
        )

    @staticmethod
    def _delta_color(kpi: KpiValue, colors: dict[str, str]) -> str:
        if (
            kpi.key == "discount_rate"
            and kpi.direction == "lower_better"
            and kpi.delta_pct is not None
            and kpi.delta_pct >= 0.25
        ):
            return _ink_hex(colors["rag_amber"])
        if kpi.rag != "none":
            return _ink_hex(_rag_hex(kpi.rag, colors))
        if kpi.delta_pct is None or abs(kpi.delta_pct) < 1e-6:
            return colors["muted"]
        favorable = kpi.delta_pct > 0 if kpi.direction == "higher_better" else kpi.delta_pct < 0
        return colors["rag_green"] if favorable else colors["muted"]

    def _add_styled_table(
        self,
        slide: Any,
        table_block: TableBlock,
        *,
        left: float,
        top: float,
        col_widths: list[float],
        header_h: float,
        row_h: float,
        colors: dict[str, str],
        currency: str,
        font_name: str,
        max_rows: int | None = None,
        header_font_pt: float = 10.0,
        body_font_pt: float = 10.0,
        highlight_mode: str = "total",
        check_breakeven_roas: bool = False,
    ) -> Any:
        rows_to_render = (
            table_block.rows[:max_rows] if max_rows is not None else list(table_block.rows)
        )
        n_rows = 1 + len(rows_to_render)
        n_cols = len(table_block.columns)
        total_w = sum(col_widths)
        total_h = header_h + len(rows_to_render) * row_h

        shape = slide.shapes.add_table(
            n_rows,
            n_cols,
            Inches(left),
            Inches(top),
            Inches(total_w),
            Inches(total_h),
        )
        table = shape.table
        table.first_row = True
        table.horz_banding = False

        for col_idx, width in enumerate(col_widths):
            table.columns[col_idx].width = Inches(width)

        table.rows[0].height = Inches(header_h)
        for col_idx, col in enumerate(table_block.columns):
            cell = table.cell(0, col_idx)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(colors["primary"])
            set_cell_borders(cell, _BORDER_TABLE, width_pt=0.75)
            set_cell_margins(cell, left_in=0.07, right_in=0.07, top_in=0.04, bottom_in=0.04)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.alignment = _align_enum(col.align)
            run = p.add_run()
            run.text = col.label
            run.font.name = font_name
            run.font.size = Pt(header_font_pt)
            run.font.bold = True
            run.font.color.rgb = _rgb(_WHITE)

        first_key = table_block.columns[0].key
        highlight_keys = set(table_block.highlight_row_keys)

        for r_idx, row_data in enumerate(rows_to_render, start=1):
            table.rows[r_idx].height = Inches(row_h)
            row_id = str(row_data.get(first_key, ""))
            is_highlighted = row_id in highlight_keys

            if is_highlighted and highlight_mode == "anomaly":
                base_fill = _tint_hex(colors["rag_red"], 0.91)
                base_text = colors["rag_red"]
                base_bold = True
            elif is_highlighted:
                base_fill = _tint_hex(colors["primary"], 0.90)
                base_text = colors["primary"]
                base_bold = True
            else:
                base_fill = _WHITE if r_idx % 2 == 1 else _SURFACE_CARD
                base_text = colors["text"]
                base_bold = False

            roas_below_be = False
            if check_breakeven_roas:
                roas_val = row_data.get("platform_roas")
                be_val = row_data.get("break_even_roas")
                if isinstance(roas_val, (int, float)) and isinstance(be_val, (int, float)):
                    roas_below_be = float(roas_val) < float(be_val)

            for col_idx, col in enumerate(table_block.columns):
                cell = table.cell(r_idx, col_idx)
                cell_fill = base_fill
                cell_text_hex = base_text
                cell_bold = base_bold

                if roas_below_be and col.key == "platform_roas":
                    cell_fill = _tint_hex(colors["rag_red"], 0.88)
                    cell_text_hex = colors["rag_red"]
                    cell_bold = True

                cell.fill.solid()
                cell.fill.fore_color.rgb = _rgb(cell_fill)
                set_cell_borders(cell, _BORDER_TABLE, width_pt=0.75)
                set_cell_margins(cell, left_in=0.07, right_in=0.07, top_in=0.04, bottom_in=0.04)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE

                raw_val = row_data.get(col.key)
                display_text = format_by_spec(
                    raw_val,
                    unit=col.unit,
                    excel_format=col.format,
                    currency=currency,
                )
                tf = cell.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.alignment = _align_enum(col.align)
                run = p.add_run()
                run.text = display_text
                run.font.name = font_name
                run.font.size = Pt(body_font_pt)
                run.font.bold = cell_bold
                run.font.color.rgb = _rgb(cell_text_hex)

        return shape

    @staticmethod
    def _resolve_logo_path(rel_path: str | None, assets_dir: Path | None) -> Path | None:
        if not rel_path or assets_dir is None:
            return None
        candidate = (assets_dir / rel_path).resolve()
        if not candidate.is_file():
            return None
        if candidate.suffix.lower() not in _SUPPORTED_RASTER_EXTS:
            return None
        return candidate

    @staticmethod
    def _insert_fitted_logo(
        slide: Any,
        logo_path: Path,
        *,
        box_left: float,
        box_top: float,
        max_w: float,
        max_h: float,
        align_right: bool = False,
    ) -> Any:
        with Image.open(logo_path) as img:
            px_w, px_h = img.size
        if px_w <= 0 or px_h <= 0:
            return None
        scale = min(max_w / px_w, max_h / px_h)
        draw_w = px_w * scale
        draw_h = px_h * scale
        left = box_left + (max_w - draw_w) if align_right else box_left + (max_w - draw_w) / 2.0
        top = box_top + (max_h - draw_h) / 2.0
        return slide.shapes.add_picture(
            str(logo_path),
            Inches(left),
            Inches(top),
            width=Inches(draw_w),
            height=Inches(draw_h),
        )

    @staticmethod
    def _find_kpi_by_key(payload: DeckPayload, key: str) -> KpiValue | None:
        for slide in payload.slides:
            if isinstance(slide, (ExecutiveSummarySlide, FinancialHealthSlide)):
                for kpi in slide.kpis:
                    if kpi.key == key:
                        return kpi
            elif isinstance(slide, ChannelMatrixSlide) and slide.overlap_kpi.key == key:
                return slide.overlap_kpi
            elif isinstance(slide, ProductRefundHealthSlide):
                for kpi in slide.promo_kpis:
                    if kpi.key == key:
                        return kpi
        return None

    # ------------------------------------------------------------------
    # Slide 1: Title & Reporting Period
    # ------------------------------------------------------------------

    def _render_slide1_title(
        self,
        slide: Any,
        slide_model: TitleSlide,
        payload: DeckPayload,
        font_name: str,
        assets_dir: Path | None,
    ) -> None:
        colors = payload.brand.colors
        # Full-bleed primary left panel
        self._add_rect(slide, 0.0, 0.0, 7.80, 7.50, fill_hex=colors["primary"])
        # Subtle right-edge accent stripe
        self._add_rect(slide, 7.80, 0.0, 0.08, 7.50, fill_hex=colors["secondary"])

        # Agency eyebrow
        self._add_textbox(
            slide,
            0.70,
            1.45,
            6.50,
            0.35,
            slide_model.agency_name.upper(),
            font_name=font_name,
            size_pt=11,
            color_hex=colors["secondary"],
            bold=True,
        )
        # Accent rule
        self._add_rect(slide, 0.70, 1.90, 1.20, 0.07, fill_hex=colors["secondary"])

        # Client name (40 pt bold white)
        self._add_textbox(
            slide,
            0.70,
            2.15,
            6.50,
            1.45,
            slide_model.client_name,
            font_name=font_name,
            size_pt=40,
            color_hex=_WHITE,
            bold=True,
            valign=MSO_ANCHOR.MIDDLE,
        )

        # Subtitle (20 pt)
        self._add_textbox(
            slide,
            0.70,
            3.72,
            6.50,
            0.48,
            slide_model.subtitle,
            font_name=font_name,
            size_pt=20,
            color_hex="#E2E8F0",
        )

        # Period badge pill
        self._add_pill(
            slide,
            0.70,
            4.46,
            2.90,
            0.52,
            slide_model.period_label,
            fill_hex=colors["accent"],
            text_hex=_WHITE,
            font_name=font_name,
            size_pt=14,
        )

        # Reporting currency & timezone note
        meta_line = (
            f"Currency: {payload.currency}   |   Timezone: {payload.reporting_timezone}   |   "
            f"Comparison: {payload.report_period.comparison_month} (MoM)"
        )
        self._add_textbox(
            slide,
            0.70,
            5.32,
            6.60,
            0.35,
            meta_line,
            font_name=font_name,
            size_pt=10,
            color_hex="#CBD5E1",
        )

        # Right panel: Agency logo or crisp wordmark (top-right, max 2.0" x 0.8")
        agency_logo = self._resolve_logo_path(payload.brand.agency_logo_path, assets_dir)
        if agency_logo is not None:
            self._insert_fitted_logo(
                slide,
                agency_logo,
                box_left=10.80,
                box_top=0.60,
                max_w=2.00,
                max_h=0.80,
                align_right=True,
            )
        else:
            self._add_textbox(
                slide,
                8.35,
                0.62,
                4.48,
                0.42,
                slide_model.agency_name,
                font_name=font_name,
                size_pt=15,
                color_hex=colors["primary"],
                bold=True,
                align=PP_ALIGN.RIGHT,
            )
            self._add_rect(slide, 11.43, 1.08, 1.40, 0.04, fill_hex=colors["accent"])

        # Right panel: Client logo or reporting period summary card
        client_logo = self._resolve_logo_path(payload.brand.client_logo_path, assets_dir)
        if client_logo is not None:
            self._insert_fitted_logo(
                slide,
                client_logo,
                box_left=8.55,
                box_top=2.35,
                max_w=4.10,
                max_h=1.60,
                align_right=False,
            )

        card_top = 4.20 if client_logo is not None else 2.55
        self._add_rect(
            slide,
            8.35,
            card_top,
            4.48,
            2.15,
            fill_hex=_SURFACE_CARD,
            line_hex=_BORDER_SUBTLE,
            line_pt=0.75,
            rounded=True,
            radius_adj=0.05,
        )
        self._add_rect(slide, 8.35, card_top, 4.48, 0.08, fill_hex=colors["primary"])
        self._add_textbox(
            slide,
            8.60,
            card_top + 0.24,
            3.98,
            0.28,
            "Inside This Review",
            font_name=font_name,
            size_pt=15,
            color_hex=colors["primary"],
            bold=True,
        )
        outline = (
            "1. Executive Summary & Blended Financial Health",
            "2. Paid Channel Matrix, Meta & Google Deep Dives",
            "3. SKU & Refund Health, Actions & Data Quality",
        )
        for index, item in enumerate(outline):
            self._add_textbox(
                slide,
                8.60,
                card_top + 0.66 + index * 0.30,
                3.98,
                0.26,
                item,
                font_name=font_name,
                size_pt=11,
                color_hex=colors["text"],
            )
        self._add_rect(slide, 8.60, card_top + 1.59, 3.98, 0.012, fill_hex=_BORDER_TABLE)
        period_range = (
            f"{payload.report_period.start_date.isoformat()} to "
            f"{payload.report_period.end_date.isoformat()}"
        )
        self._add_textbox(
            slide,
            8.60,
            card_top + 1.73,
            3.98,
            0.30,
            f"Reporting Window: {period_range}",
            font_name=font_name,
            size_pt=10,
            color_hex=colors["muted"],
        )

        # Slide 1 footer: footer_text only (per DATA_CONTRACTS.md Sec 6.3 #1)
        self._add_textbox(
            slide,
            8.35,
            7.00,
            4.48,
            0.26,
            payload.brand.footer_text,
            font_name=font_name,
            size_pt=8,
            color_hex=colors["muted"],
            align=PP_ALIGN.RIGHT,
        )

    # ------------------------------------------------------------------
    # Slide 2: Executive Summary
    # ------------------------------------------------------------------

    def _render_slide2_executive_summary(
        self,
        slide: Any,
        slide_model: ExecutiveSummarySlide,
        payload: DeckPayload,
        font_name: str,
    ) -> None:
        colors = payload.brand.colors
        self._add_header(
            slide,
            title=slide_model.title,
            takeaway=None,
            payload=payload,
            font_name=font_name,
            show_takeaway=False,
        )

        # Overall RAG banner (y=1.08..1.60) combining status pill + headline
        rag_color = _rag_hex(slide_model.overall_rag, colors)
        self._add_rect(
            slide,
            0.50,
            1.08,
            12.333,
            0.52,
            fill_hex=_tint_hex(rag_color, 0.89),
            line_hex=rag_color,
            line_pt=1.0,
            rounded=True,
            radius_adj=0.14,
        )
        self._add_pill(
            slide,
            0.62,
            1.16,
            2.35,
            0.36,
            f"OVERALL STATUS: {slide_model.overall_rag.upper()}",
            fill_hex=rag_color,
            text_hex=_WHITE,
            font_name=font_name,
            size_pt=9.5,
        )
        headline = slide_model.takeaway or payload.narrative.headline
        self._add_textbox(
            slide,
            3.10,
            1.10,
            9.60,
            0.48,
            headline,
            font_name=font_name,
            size_pt=12.5,
            color_hex=colors["text"],
            bold=True,
            valign=MSO_ANCHOR.MIDDLE,
        )

        # 4 KPI cards across 12.333"
        gap = 0.20
        card_w = (12.333 - 3 * gap) / 4.0
        for idx, kpi in enumerate(slide_model.kpis):
            self._add_kpi_card(
                slide,
                kpi,
                left=0.50 + idx * (card_w + gap),
                top=1.74,
                width=card_w,
                height=1.38,
                colors=colors,
                currency=payload.currency,
                font_name=font_name,
            )

        # Left column (cols 1-7): 3 impact bullets with colored RAG dots
        self._add_rect(
            slide,
            0.50,
            3.30,
            7.05,
            3.08,
            fill_hex=_WHITE,
            line_hex=_BORDER_SUBTLE,
            line_pt=0.75,
            rounded=True,
            radius_adj=0.04,
        )
        self._add_textbox(
            slide,
            0.72,
            3.42,
            6.60,
            0.30,
            "Key Performance Drivers",
            font_name=font_name,
            size_pt=12,
            color_hex=colors["primary"],
            bold=True,
        )
        self._add_rect(slide, 0.72, 3.74, 6.60, 0.015, fill_hex=_BORDER_SUBTLE)

        bullets = [
            payload.narrative.impact_bullets[i]
            for i in slide_model.impact_bullet_refs
            if 0 <= i < len(payload.narrative.impact_bullets)
        ]
        for b_idx, bullet in enumerate(bullets[:3]):
            row_y = 3.90 + b_idx * 0.78
            dot = slide.shapes.add_shape(
                MSO_SHAPE.OVAL,
                Inches(0.76),
                Inches(row_y + 0.08),
                Inches(0.16),
                Inches(0.16),
            )
            dot.fill.solid()
            dot.fill.fore_color.rgb = _rgb(_rag_hex(bullet.rag, colors))
            dot.line.fill.background()

            self._add_textbox(
                slide,
                1.04,
                row_y,
                6.28,
                0.70,
                bullet.text,
                font_name=font_name,
                size_pt=12.5,
                color_hex=colors["text"],
                line_spacing=1.12,
            )

        # Right column (cols 8-12): stacked Wins & Risks cards
        self._render_list_card(
            slide,
            title="Wins",
            items=payload.narrative.wins[:3],
            left=7.75,
            top=3.30,
            width=5.083,
            height=1.46,
            accent_hex=colors["rag_green"],
            text_hex=colors["text"],
            font_name=font_name,
        )
        self._render_list_card(
            slide,
            title="Risks",
            items=payload.narrative.risks[:3],
            left=7.75,
            top=4.92,
            width=5.083,
            height=1.46,
            accent_hex=colors["rag_red"],
            text_hex=colors["text"],
            font_name=font_name,
        )

        self._add_footnotes_and_footer(
            slide,
            slide_number=2,
            footnote_ids=slide_model.footnote_ids,
            footnotes_map={},
            payload=payload,
            font_name=font_name,
        )

    def _render_list_card(
        self,
        slide: Any,
        *,
        title: str,
        items: list[str],
        left: float,
        top: float,
        width: float,
        height: float,
        accent_hex: str,
        text_hex: str,
        font_name: str,
    ) -> None:
        self._add_rect(
            slide,
            left,
            top,
            width,
            height,
            fill_hex=_SURFACE_CARD,
            line_hex=_BORDER_SUBTLE,
            line_pt=0.75,
            rounded=True,
            radius_adj=0.05,
        )
        self._add_rect(slide, left, top + 0.04, 0.08, height - 0.08, fill_hex=accent_hex)
        self._add_textbox(
            slide,
            left + 0.20,
            top + 0.09,
            width - 0.30,
            0.26,
            title,
            font_name=font_name,
            size_pt=11.5,
            color_hex=accent_hex,
            bold=True,
        )
        tb = slide.shapes.add_textbox(
            Inches(left + 0.20),
            Inches(top + 0.36),
            Inches(width - 0.30),
            Inches(height - 0.42),
        )
        tf = tb.text_frame
        tf.word_wrap = True
        tf.margin_left = Inches(0.02)
        tf.margin_right = Inches(0.02)
        tf.margin_top = Inches(0.01)
        tf.margin_bottom = Inches(0.01)
        for idx, item in enumerate(items):
            p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
            p.space_after = Pt(4)
            p.line_spacing = 1.08
            run = p.add_run()
            run.text = f"- {item}"
            run.font.name = font_name
            run.font.size = Pt(10.5)
            run.font.color.rgb = _rgb(text_hex)

    # ------------------------------------------------------------------
    # Slide 3: Financial & Efficiency Health
    # ------------------------------------------------------------------

    def _render_slide3_financial_health(
        self,
        slide: Any,
        slide_model: FinancialHealthSlide,
        payload: DeckPayload,
        font_name: str,
        footnotes_map: dict[str, str],
    ) -> str:
        colors = payload.brand.colors
        self._add_header(
            slide,
            title=slide_model.title,
            takeaway=slide_model.takeaway,
            payload=payload,
            font_name=font_name,
        )

        # 5 KPI cards in a single row
        gap = 0.16
        card_w = (12.333 - 4 * gap) / 5.0
        for idx, kpi in enumerate(slide_model.kpis):
            self._add_kpi_card(
                slide,
                kpi,
                left=0.50 + idx * (card_w + gap),
                top=1.56,
                width=card_w,
                height=1.34,
                colors=colors,
                currency=payload.currency,
                font_name=font_name,
                compact=True,
            )

        # 300-DPI Matplotlib combo chart at exact 12.33" x 3.25"
        chart_w = 12.33
        chart_h = 3.25
        png_bytes = render_combo_bar_line_chart(
            slide_model.chart,
            colors=colors,
            font_stack=payload.brand.font_stack,
            currency=payload.currency,
            width_in=chart_w,
            height_in=chart_h,
            highlight_last=True,
            strict_fonts=self._strict_fonts,
        )
        pic = slide.shapes.add_picture(
            io.BytesIO(png_bytes),
            Inches(0.50),
            Inches(3.08),
            width=Inches(chart_w),
            height=Inches(chart_h),
        )
        set_shape_alt_text(pic, slide_model.chart.alt_text)
        set_slide_notes(slide, build_chart_notes_text(slide_model.chart, payload.currency))

        self._add_footnotes_and_footer(
            slide,
            slide_number=3,
            footnote_ids=slide_model.footnote_ids,
            footnotes_map=footnotes_map,
            payload=payload,
            font_name=font_name,
        )
        return f"slide3_{slide_model.chart.block_id}.png"

    # ------------------------------------------------------------------
    # Slide 4: Paid Channel Matrix
    # ------------------------------------------------------------------

    def _render_slide4_channel_matrix(
        self,
        slide: Any,
        slide_model: ChannelMatrixSlide,
        payload: DeckPayload,
        font_name: str,
        footnotes_map: dict[str, str],
    ) -> None:
        colors = payload.brand.colors
        self._add_header(
            slide,
            title=slide_model.title,
            takeaway=slide_model.takeaway,
            payload=payload,
            font_name=font_name,
        )

        # Left 7.9" native editable channel matrix table
        self._add_textbox(
            slide,
            0.50,
            1.60,
            7.90,
            0.28,
            "Channel Spend & Platform-Reported Attribution",
            font_name=font_name,
            size_pt=11.5,
            color_hex=colors["primary"],
            bold=True,
        )
        n_cols = len(slide_model.table.columns)
        col_widths = (
            [1.25, 1.20, 1.55, 1.30, 1.25, 1.35] if n_cols == 6 else [7.90 / n_cols] * n_cols
        )

        self._add_styled_table(
            slide,
            slide_model.table,
            left=0.50,
            top=1.94,
            col_widths=col_widths,
            header_h=0.48,
            row_h=0.54,
            colors=colors,
            currency=payload.currency,
            font_name=font_name,
            header_font_pt=10.0,
            body_font_pt=10.5,
            highlight_mode="total",
            check_breakeven_roas=True,
        )

        # Right 4.18" stacked Overlap Ratio card + Blended MER card + diagnostic box
        right_x = 8.65
        right_w = 4.183

        self._add_kpi_card(
            slide,
            slide_model.overlap_kpi,
            left=right_x,
            top=1.64,
            width=right_w,
            height=1.42,
            colors=colors,
            currency=payload.currency,
            font_name=font_name,
        )

        mer_kpi = self._find_kpi_by_key(payload, slide_model.mer_kpi_ref)
        if mer_kpi is not None:
            self._add_kpi_card(
                slide,
                mer_kpi,
                left=right_x,
                top=3.22,
                width=right_w,
                height=1.42,
                colors=colors,
                currency=payload.currency,
                font_name=font_name,
            )

        # Short attribution diagnostic card
        diag_top = 4.80
        diag_h = 1.48
        diag_accent = _rag_hex(slide_model.overlap_kpi.rag, colors)
        self._add_rect(
            slide,
            right_x,
            diag_top,
            right_w,
            diag_h,
            fill_hex=_tint_hex(diag_accent, 0.91),
            line_hex=diag_accent,
            line_pt=0.9,
            rounded=True,
            radius_adj=0.05,
        )
        self._add_rect(slide, right_x, diag_top + 0.04, 0.08, diag_h - 0.08, fill_hex=diag_accent)
        self._add_textbox(
            slide,
            right_x + 0.20,
            diag_top + 0.10,
            right_w - 0.30,
            0.26,
            "Attribution Diagnostic",
            font_name=font_name,
            size_pt=10.5,
            color_hex=_ink_hex(diag_accent),
            bold=True,
        )
        overlap_str = format_by_spec(
            slide_model.overlap_kpi.value,
            unit=slide_model.overlap_kpi.unit,
            excel_format=slide_model.overlap_kpi.format,
            currency=payload.currency,
        )
        mer_str = (
            format_by_spec(
                mer_kpi.value,
                unit=mer_kpi.unit,
                excel_format=mer_kpi.format,
                currency=payload.currency,
            )
            if mer_kpi is not None
            else "--"
        )
        diag_body = (
            f"Combined platform revenue is {overlap_str} Shopify Net Sales. "
            f"Use Blended MER ({mer_str}) on reconciled Shopify Net Sales for budget pacing."
        )
        self._add_textbox(
            slide,
            right_x + 0.20,
            diag_top + 0.38,
            right_w - 0.30,
            diag_h - 0.46,
            diag_body,
            font_name=font_name,
            size_pt=10.5,
            color_hex=colors["text"],
            line_spacing=1.15,
        )

        self._add_footnotes_and_footer(
            slide,
            slide_number=4,
            footnote_ids=slide_model.footnote_ids,
            footnotes_map=footnotes_map,
            payload=payload,
            font_name=font_name,
        )

    # ------------------------------------------------------------------
    # Slide 5: Meta Ads Deep Dive
    # ------------------------------------------------------------------

    def _render_slide5_meta_deep_dive(
        self,
        slide: Any,
        slide_model: MetaDeepDiveSlide,
        payload: DeckPayload,
        font_name: str,
        footnotes_map: dict[str, str],
    ) -> str:
        colors = payload.brand.colors
        self._add_header(
            slide,
            title=slide_model.title,
            takeaway=slide_model.takeaway,
            payload=payload,
            font_name=font_name,
        )

        # Left 6.8" 300-DPI Matplotlib Spend / ROAS combo chart
        chart_w = 6.80
        chart_h = 4.60
        png_bytes = render_combo_bar_line_chart(
            slide_model.chart,
            colors=colors,
            font_stack=payload.brand.font_stack,
            currency=payload.currency,
            width_in=chart_w,
            height_in=chart_h,
            highlight_last=True,
            strict_fonts=self._strict_fonts,
        )
        pic = slide.shapes.add_picture(
            io.BytesIO(png_bytes),
            Inches(0.50),
            Inches(1.64),
            width=Inches(chart_w),
            height=Inches(chart_h),
        )
        set_shape_alt_text(pic, slide_model.chart.alt_text)
        set_slide_notes(slide, build_chart_notes_text(slide_model.chart, payload.currency))

        # Right 5.333" native editable top-5 campaigns table
        right_x = 7.50
        right_w = 5.333
        self._add_textbox(
            slide,
            right_x,
            1.64,
            right_w,
            0.28,
            "Top Meta Campaigns by Spend",
            font_name=font_name,
            size_pt=11.5,
            color_hex=colors["primary"],
            bold=True,
        )
        n_cols = len(slide_model.table.columns)
        col_widths = [2.183, 0.85, 0.85, 0.70, 0.75] if n_cols == 5 else [right_w / n_cols] * n_cols

        self._add_styled_table(
            slide,
            slide_model.table,
            left=right_x,
            top=1.98,
            col_widths=col_widths,
            header_h=0.46,
            row_h=0.68,
            colors=colors,
            currency=payload.currency,
            font_name=font_name,
            max_rows=5,
            header_font_pt=9.5,
            body_font_pt=9.5,
        )

        self._add_footnotes_and_footer(
            slide,
            slide_number=5,
            footnote_ids=slide_model.footnote_ids,
            footnotes_map=footnotes_map,
            payload=payload,
            font_name=font_name,
        )
        return f"slide5_{slide_model.chart.block_id}.png"

    # ------------------------------------------------------------------
    # Slide 6: Google Ads Deep Dive
    # ------------------------------------------------------------------

    def _render_slide6_google_deep_dive(
        self,
        slide: Any,
        slide_model: GoogleDeepDiveSlide,
        payload: DeckPayload,
        font_name: str,
        footnotes_map: dict[str, str],
    ) -> None:
        colors = payload.brand.colors
        self._add_header(
            slide,
            title=slide_model.title,
            takeaway=slide_model.takeaway,
            payload=payload,
            font_name=font_name,
        )

        # Left 5.8" native editable segment table
        self._add_textbox(
            slide,
            0.50,
            1.64,
            5.80,
            0.28,
            "Google Ads Performance by Segment",
            font_name=font_name,
            size_pt=11.5,
            color_hex=colors["primary"],
            bold=True,
        )
        n_cols = len(slide_model.table.columns)
        col_widths = [1.30, 1.05, 1.25, 1.25, 0.95] if n_cols == 5 else [5.80 / n_cols] * n_cols

        self._add_styled_table(
            slide,
            slide_model.table,
            left=0.50,
            top=1.98,
            col_widths=col_widths,
            header_h=0.48,
            row_h=0.56,
            colors=colors,
            currency=payload.currency,
            font_name=font_name,
            header_font_pt=9.5,
            body_font_pt=10.0,
        )

        # Right 6.283" native python-pptx single-series COLUMN_CLUSTERED bar chart
        chart_block = slide_model.chart
        primary_series = chart_block.series[0]
        chart_data = CategoryChartData()
        chart_data.categories = list(chart_block.categories)
        numeric_values = [0.0 if v is None else float(v) for v in primary_series.values]
        chart_data.add_series(
            primary_series.name,
            tuple(numeric_values),
            number_format=primary_series.format,
        )

        chart_shape = slide.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED,
            Inches(6.55),
            Inches(1.64),
            Inches(6.283),
            Inches(4.55),
            chart_data,
        )
        chart = chart_shape.chart
        chart.has_legend = False
        set_chart_default_font(chart, font_name, size_pt=10.0)

        chart.has_title = True
        chart.chart_title.text_frame.clear()
        title_p = chart.chart_title.text_frame.paragraphs[0]
        title_run = title_p.add_run()
        title_run.text = f"Google Ads {primary_series.name} by Segment"
        title_run.font.name = font_name
        title_run.font.size = Pt(12)
        title_run.font.bold = True
        title_run.font.color.rgb = _rgb(colors["primary"])

        plot = chart.plots[0]
        plot.gap_width = 85
        series_obj = plot.series[0]
        series_obj.format.fill.solid()
        series_obj.format.fill.fore_color.rgb = _rgb(colors["primary"])
        series_obj.format.line.fill.background()

        plot.has_data_labels = True
        data_labels = plot.data_labels
        data_labels.number_format = primary_series.format
        data_labels.number_format_is_linked = False
        data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
        data_labels.font.name = font_name
        data_labels.font.size = Pt(10)
        data_labels.font.bold = True
        data_labels.font.color.rgb = _rgb(colors["text"])

        val_axis = chart.value_axis
        val_axis.minimum_scale = 0.0
        val_axis.has_major_gridlines = True
        set_axis_gridlines_color(val_axis, _BORDER_TABLE, width_pt=0.5)
        val_axis.tick_labels.number_format = primary_series.format
        val_axis.tick_labels.number_format_is_linked = False
        val_axis.tick_labels.font.name = font_name
        val_axis.tick_labels.font.size = Pt(9.5)
        val_axis.tick_labels.font.color.rgb = _rgb(colors["muted"])

        cat_axis = chart.category_axis
        cat_axis.has_major_gridlines = False
        cat_axis.tick_labels.font.name = font_name
        cat_axis.tick_labels.font.size = Pt(10)
        cat_axis.tick_labels.font.color.rgb = _rgb(colors["text"])

        # Explicitly populate OOXML c:strCache and c:numCache for LibreOffice/Keynote
        populate_chart_caches(
            chart,
            categories=chart_block.categories,
            series_name=primary_series.name,
            values=primary_series.values,
            num_format=primary_series.format,
        )
        set_shape_alt_text(chart_shape, chart_block.alt_text)

        self._add_footnotes_and_footer(
            slide,
            slide_number=6,
            footnote_ids=slide_model.footnote_ids,
            footnotes_map=footnotes_map,
            payload=payload,
            font_name=font_name,
        )

    # ------------------------------------------------------------------
    # Slide 7: Product, Promo & Refund Health
    # ------------------------------------------------------------------

    def _render_slide7_product_refund_health(
        self,
        slide: Any,
        slide_model: ProductRefundHealthSlide,
        payload: DeckPayload,
        font_name: str,
        footnotes_map: dict[str, str],
    ) -> None:
        colors = payload.brand.colors
        self._add_header(
            slide,
            title=slide_model.title,
            takeaway=slide_model.takeaway,
            payload=payload,
            font_name=font_name,
        )

        # Left 7.0" native editable top-8 SKU table
        self._add_textbox(
            slide,
            0.50,
            1.60,
            7.00,
            0.28,
            "Top SKUs by Net Line Sales & Allocated Refund Rate",
            font_name=font_name,
            size_pt=11.5,
            color_hex=colors["primary"],
            bold=True,
        )
        n_cols = len(slide_model.sku_table.columns)
        col_widths = [2.25, 1.15, 1.95, 1.65] if n_cols == 4 else [7.00 / n_cols] * n_cols

        self._add_styled_table(
            slide,
            slide_model.sku_table,
            left=0.50,
            top=1.94,
            col_widths=col_widths,
            header_h=0.44,
            row_h=0.46,
            colors=colors,
            currency=payload.currency,
            font_name=font_name,
            max_rows=8,
            header_font_pt=10.0,
            body_font_pt=10.0,
            highlight_mode="anomaly",
        )

        # Right 5.083" column: 3 stacked Promo KPI cards + Refund Anomaly Callout
        right_x = 7.75
        right_w = 5.083
        for idx, kpi in enumerate(slide_model.promo_kpis):
            self._add_horizontal_kpi_card(
                slide,
                kpi,
                left=right_x,
                top=1.62 + idx * 1.00,
                width=right_w,
                height=0.88,
                colors=colors,
                currency=payload.currency,
                font_name=font_name,
            )

        # Refund Anomaly Callout card
        callout = slide_model.callout
        sev_hex = _rag_hex(callout.severity, colors)
        callout_top = 4.70
        callout_h = 1.12
        self._add_rect(
            slide,
            right_x,
            callout_top,
            right_w,
            callout_h,
            fill_hex=_tint_hex(sev_hex, 0.90),
            line_hex=sev_hex,
            line_pt=1.25,
            rounded=True,
            radius_adj=0.05,
        )
        self._add_rect(slide, right_x, callout_top + 0.04, 0.09, callout_h - 0.08, fill_hex=sev_hex)
        self._add_textbox(
            slide,
            right_x + 0.22,
            callout_top + 0.12,
            right_w - 0.34,
            0.28,
            f"REFUND ANOMALY ({callout.severity.upper()})",
            font_name=font_name,
            size_pt=10.5,
            color_hex=_ink_hex(sev_hex),
            bold=True,
        )
        self._add_textbox(
            slide,
            right_x + 0.22,
            callout_top + 0.44,
            right_w - 0.34,
            callout_h - 0.54,
            callout.text,
            font_name=font_name,
            size_pt=11.5,
            color_hex=colors["text"],
            line_spacing=1.18,
        )

        self._add_footnotes_and_footer(
            slide,
            slide_number=7,
            footnote_ids=slide_model.footnote_ids,
            footnotes_map=footnotes_map,
            payload=payload,
            font_name=font_name,
        )

    # ------------------------------------------------------------------
    # Slide 8: Next-Month Action Plan & Data-Quality Scorecard
    # ------------------------------------------------------------------

    def _render_slide8_action_plan_dq(
        self,
        slide: Any,
        slide_model: ActionPlanDqSlide,
        payload: DeckPayload,
        font_name: str,
        footnotes_map: dict[str, str],
    ) -> None:
        colors = payload.brand.colors
        self._add_header(
            slide,
            title=slide_model.title,
            takeaway=slide_model.takeaway,
            payload=payload,
            font_name=font_name,
        )

        # Left 6.8" native editable Action Plan table
        self._add_textbox(
            slide,
            0.50,
            1.60,
            6.80,
            0.28,
            "Next-Month Action Plan",
            font_name=font_name,
            size_pt=11.5,
            color_hex=colors["primary"],
            bold=True,
        )
        actions = payload.narrative.next_month_actions
        self._render_action_plan_table(
            slide,
            actions=actions,
            left=0.50,
            top=1.94,
            col_widths=[0.48, 3.72, 1.45, 1.15],
            colors=colors,
            font_name=font_name,
        )

        # Right 5.283" DQ Scorecard panel
        right_x = 7.55
        right_w = 5.283
        scorecard = payload.data_quality.scorecard
        status_hex = _rag_hex(scorecard.overall_status, colors)

        self._add_textbox(
            slide,
            right_x,
            1.60,
            3.50,
            0.30,
            "Data-Quality Scorecard",
            font_name=font_name,
            size_pt=11.5,
            color_hex=colors["primary"],
            bold=True,
        )
        self._add_pill(
            slide,
            right_x + right_w - 1.55,
            1.58,
            1.55,
            0.32,
            f"STATUS: {scorecard.overall_status.upper()}",
            fill_hex=_tint_hex(status_hex, 0.86),
            border_hex=status_hex,
            text_hex=_ink_hex(status_hex),
            font_name=font_name,
            size_pt=9.0,
        )

        # Compact Pass / Warn / Error KPI strip
        strip_gap = 0.14
        tile_w = (right_w - 2 * strip_gap) / 3.0
        summary_tiles = [
            ("PASSED", scorecard.counts.pass_count, colors["rag_green"]),
            ("WARNINGS", scorecard.counts.warn, colors["rag_amber"]),
            (
                "ERRORS",
                scorecard.counts.error,
                colors["rag_red"] if scorecard.counts.error else "#CBD5E1",
            ),
        ]
        for idx, (label, count, accent) in enumerate(summary_tiles):
            tx = right_x + idx * (tile_w + strip_gap)
            self._add_rect(
                slide,
                tx,
                2.00,
                tile_w,
                0.76,
                fill_hex=_SURFACE_CARD,
                line_hex=_BORDER_SUBTLE,
                line_pt=0.75,
                rounded=True,
                radius_adj=0.08,
            )
            self._add_rect(slide, tx, 2.00, tile_w, 0.06, fill_hex=accent)
            self._add_textbox(
                slide,
                tx + 0.06,
                2.10,
                tile_w - 0.12,
                0.22,
                label,
                font_name=font_name,
                size_pt=8.0,
                color_hex=colors["muted"],
                bold=True,
                align=PP_ALIGN.CENTER,
            )
            self._add_textbox(
                slide,
                tx + 0.06,
                2.32,
                tile_w - 0.12,
                0.38,
                str(count),
                font_name=font_name,
                size_pt=19,
                color_hex=_ink_hex(accent) if count > 0 or label == "PASSED" else colors["muted"],
                bold=True,
                align=PP_ALIGN.CENTER,
            )

        # Concise DQ Checks table
        selected_checks = self._select_dq_checks(scorecard.checks, max_rows=5)
        self._render_dq_checks_table(
            slide,
            checks=selected_checks,
            refund_date=next(
                (
                    alert.scope["date"]
                    for alert in payload.data_quality.alerts
                    if alert.source_check_id == "assert_refund_rate_warn" and "date" in alert.scope
                ),
                None,
            ),
            left=right_x,
            top=2.90,
            col_widths=[2.683, 0.78, 0.92, 0.90],
            colors=colors,
            font_name=font_name,
            currency=payload.currency,
        )

        # Compact exclusion metrics card
        ex = scorecard.exclusions
        excl_top = 5.54
        self._add_rect(
            slide,
            right_x,
            excl_top,
            right_w,
            0.76,
            fill_hex=_SURFACE_CARD,
            line_hex=_BORDER_SUBTLE,
            line_pt=0.75,
            rounded=True,
            radius_adj=0.06,
        )
        excl_text = (
            f"Exclusions: {ex.voided_orders} voided, {ex.pending_orders} pending, "
            f"{ex.null_customer_key_orders} null customer orders\n"
            f"Direct/Organic: {format_percent(ex.direct_or_organic_share)}   |   "
            f"Unmapped Rev Share: {format_percent(ex.unmapped_revenue_share)}"
        )
        self._add_textbox(
            slide,
            right_x + 0.12,
            excl_top + 0.08,
            right_w - 0.24,
            0.60,
            excl_text,
            font_name=font_name,
            size_pt=8.8,
            color_hex=colors["muted"],
            line_spacing=1.22,
        )

        self._add_footnotes_and_footer(
            slide,
            slide_number=8,
            footnote_ids=slide_model.footnote_ids,
            footnotes_map={
                **footnotes_map,
                "fn_dq_persistence": footnotes_map.get("fn_dq_persistence", "")
                + " Checks: "
                + ", ".join(check.check_id for check in selected_checks),
            },
            payload=payload,
            font_name=font_name,
        )

    def _render_action_plan_table(
        self,
        slide: Any,
        *,
        actions: list[Any],
        left: float,
        top: float,
        col_widths: list[float],
        colors: dict[str, str],
        font_name: str,
    ) -> None:
        headers = [
            ("#", PP_ALIGN.CENTER),
            ("Action", PP_ALIGN.LEFT),
            ("Owner", PP_ALIGN.LEFT),
            ("Target", PP_ALIGN.RIGHT),
        ]
        header_h = 0.44
        row_h = min(0.84, 3.85 / max(1, len(actions)))
        shape = slide.shapes.add_table(
            1 + len(actions),
            4,
            Inches(left),
            Inches(top),
            Inches(sum(col_widths)),
            Inches(header_h + len(actions) * row_h),
        )
        table = shape.table
        table.first_row = True
        table.horz_banding = False
        for c_idx, width in enumerate(col_widths):
            table.columns[c_idx].width = Inches(width)

        table.rows[0].height = Inches(header_h)
        for c_idx, (label, align) in enumerate(headers):
            cell = table.cell(0, c_idx)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(colors["primary"])
            set_cell_borders(cell, _BORDER_TABLE, width_pt=0.75)
            set_cell_margins(cell, left_in=0.07, right_in=0.07, top_in=0.04, bottom_in=0.04)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = cell.text_frame.paragraphs[0]
            p.alignment = align
            run = p.add_run()
            run.text = label
            run.font.name = font_name
            run.font.size = Pt(10)
            run.font.bold = True
            run.font.color.rgb = _rgb(_WHITE)

        for r_idx, item in enumerate(actions, start=1):
            table.rows[r_idx].height = Inches(row_h)
            bg = _WHITE if r_idx % 2 == 1 else _SURFACE_CARD
            row_cells = [
                (str(item.priority), PP_ALIGN.CENTER, True, colors["primary"]),
                (item.action, PP_ALIGN.LEFT, False, colors["text"]),
                (item.owner, PP_ALIGN.LEFT, False, colors["muted"]),
                (item.target, PP_ALIGN.RIGHT, True, colors["accent"]),
            ]
            for c_idx, (val, align, is_bold, color_hex) in enumerate(row_cells):
                cell = table.cell(r_idx, c_idx)
                cell.fill.solid()
                cell.fill.fore_color.rgb = _rgb(bg)
                set_cell_borders(cell, _BORDER_TABLE, width_pt=0.75)
                set_cell_margins(cell, left_in=0.07, right_in=0.07, top_in=0.04, bottom_in=0.04)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf = cell.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.alignment = align
                run = p.add_run()
                run.text = val
                run.font.name = font_name
                run.font.size = Pt(9.8)
                run.font.bold = is_bold
                run.font.color.rgb = _rgb(color_hex)

    @staticmethod
    def _select_dq_checks(checks: list[DqCheck], *, max_rows: int = 5) -> list[DqCheck]:
        priority_alerts = [c for c in checks if c.status in {"error", "fail", "warn"}]
        key_passing = [
            c
            for c in checks
            if c not in priority_alerts
            and (
                c.category in {"reconciliation", "attribution"}
                or "reconciliation" in c.check_id
                or "overlap" in c.check_id
            )
        ]
        others = [c for c in checks if c not in priority_alerts and c not in key_passing]
        combined = [*priority_alerts, *key_passing, *others]
        return combined[:max_rows]

    @staticmethod
    def _format_dq_metric(value: float | None, check_id: str, *, currency: str = "USD") -> str:
        if value is None:
            return "--"
        if "exceeding_total" in check_id or "amount" in check_id:
            return format_currency(value, currency=currency, decimals=2)
        if "ratio" in check_id or "roas" in check_id or "mer" in check_id:
            return f"{value:.2f}x"
        if any(
            tok in check_id for tok in ("rate", "share", "reconciliation", "swing", "deviation")
        ):
            return f"{value * 100:.2f}%"
        if any(tok in check_id for tok in ("coverage", "count", "rows")):
            return f"{int(round(value)):,}"
        return f"{value:,.2f}"

    @staticmethod
    def _dq_label(check_id: str, refund_date: str | None) -> str:
        labels = {
            "assert_overlap_ratio_warn": "Cross-channel overlap ratio",
            "assert_refund_rate_warn": "Peak daily refund rate",
            "assert_line_item_reconciliation": "Line-item vs order subtotal recon",
            "assert_overlap_ratio_bounds": "Overlap ratio sanity bounds",
            "assert_refund_not_exceeding_total": "Refund vs order total cap",
        }
        label = labels.get(
            check_id, check_id.removeprefix("assert_").replace("_", " ").capitalize()
        )
        if check_id == "assert_refund_rate_warn" and refund_date:
            try:
                day = date.fromisoformat(refund_date)
            except ValueError:
                return label
            return f"{label} ({day:%b} {day.day})"
        return label

    def _render_dq_checks_table(
        self,
        slide: Any,
        *,
        checks: list[DqCheck],
        refund_date: str | None,
        left: float,
        top: float,
        col_widths: list[float],
        colors: dict[str, str],
        font_name: str,
        currency: str = "USD",
    ) -> None:
        headers = [
            ("Check", PP_ALIGN.LEFT),
            ("Status", PP_ALIGN.CENTER),
            ("Observed", PP_ALIGN.RIGHT),
            ("Limit", PP_ALIGN.RIGHT),
        ]
        header_h = 0.38
        row_h = 0.42
        shape = slide.shapes.add_table(
            1 + len(checks),
            4,
            Inches(left),
            Inches(top),
            Inches(sum(col_widths)),
            Inches(header_h + len(checks) * row_h),
        )
        table = shape.table
        table.first_row = True
        table.horz_banding = False
        for c_idx, width in enumerate(col_widths):
            table.columns[c_idx].width = Inches(width)

        table.rows[0].height = Inches(header_h)
        for c_idx, (label, align) in enumerate(headers):
            cell = table.cell(0, c_idx)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(colors["primary"])
            set_cell_borders(cell, _BORDER_TABLE, width_pt=0.75)
            set_cell_margins(cell, left_in=0.06, right_in=0.06, top_in=0.03, bottom_in=0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = cell.text_frame.paragraphs[0]
            p.alignment = align
            run = p.add_run()
            run.text = label
            run.font.name = font_name
            run.font.size = Pt(9.0)
            run.font.bold = True
            run.font.color.rgb = _rgb(_WHITE)

        for r_idx, chk in enumerate(checks, start=1):
            table.rows[r_idx].height = Inches(row_h)
            status_hex = _rag_hex(chk.status, colors)
            bg = _WHITE if r_idx % 2 == 1 else _SURFACE_CARD
            observed = self._format_dq_metric(chk.observed, chk.check_id, currency=currency)
            limit = self._format_dq_metric(chk.threshold, chk.check_id, currency=currency)
            if chk.check_id == "assert_refund_not_exceeding_total":
                if chk.observed is not None:
                    observed = (
                        f"+{observed}"
                        if chk.observed > 0
                        else f"{format_currency(0, currency=currency, decimals=2)} excess"
                    )
                if chk.threshold is not None:
                    limit = f"<= {limit}"
            row_cells = [
                (
                    self._dq_label(chk.check_id, refund_date),
                    PP_ALIGN.LEFT,
                    False,
                    colors["text"],
                    bg,
                ),
                (
                    chk.status.upper(),
                    PP_ALIGN.CENTER,
                    True,
                    _ink_hex(status_hex),
                    _tint_hex(status_hex, 0.88),
                ),
                (
                    observed,
                    PP_ALIGN.RIGHT,
                    False,
                    colors["text"],
                    bg,
                ),
                (
                    limit,
                    PP_ALIGN.RIGHT,
                    False,
                    colors["muted"],
                    bg,
                ),
            ]
            for c_idx, (val, align, is_bold, color_hex, cell_bg) in enumerate(row_cells):
                cell = table.cell(r_idx, c_idx)
                cell.fill.solid()
                cell.fill.fore_color.rgb = _rgb(cell_bg)
                set_cell_borders(cell, _BORDER_TABLE, width_pt=0.75)
                set_cell_margins(cell, left_in=0.06, right_in=0.06, top_in=0.03, bottom_in=0.03)
                cell.vertical_anchor = MSO_ANCHOR.MIDDLE
                tf = cell.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.alignment = align
                run = p.add_run()
                run.text = val
                run.font.name = font_name
                run.font.size = Pt(8.5)
                run.font.bold = is_bold
                run.font.color.rgb = _rgb(color_hex)
