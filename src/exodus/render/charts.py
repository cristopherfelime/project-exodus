"""300-DPI headless Matplotlib combo chart rendering for Slides 3 and 5."""

from __future__ import annotations

import io
import re
from collections.abc import Sequence

import matplotlib

matplotlib.use("Agg")

from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ticker import FuncFormatter, MaxNLocator  # noqa: E402

from exodus.payload.formatting import (  # noqa: E402
    format_by_spec,
    format_compact_currency,
    format_percent,
    format_ratio,
)
from exodus.payload.models import ChartBlock, ChartSeries  # noqa: E402
from exodus.render.fonts import configure_matplotlib_fonts  # noqa: E402

CHART_DPI = 300

_YYYY_MM_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_MONTH_ABBR: dict[str, str] = {
    "01": "Jan",
    "02": "Feb",
    "03": "Mar",
    "04": "Apr",
    "05": "May",
    "06": "Jun",
    "07": "Jul",
    "08": "Aug",
    "09": "Sep",
    "10": "Oct",
    "11": "Nov",
    "12": "Dec",
}


def format_month_label(raw: str) -> str:
    """Convert ``YYYY-MM`` category labels to compact ``MMM 'YY`` format."""
    match = _YYYY_MM_RE.fullmatch(raw.strip())
    if not match:
        return raw
    year, month = match.groups()
    return f"{_MONTH_ABBR[month]} '{year[2:]}"


def _format_axis_tick(value: float, fmt: str, currency: str) -> str:
    if "$" in fmt:
        return format_compact_currency(value, currency=currency)
    if "%" in fmt:
        return format_percent(value, decimals=0)
    if '"x"' in fmt or fmt.endswith("x"):
        return format_ratio(value, decimals=1)
    return f"{value:,.0f}"


def _select_bar_and_line_series(
    series: Sequence[ChartSeries],
) -> tuple[ChartSeries, ChartSeries | None]:
    bar_series = next((s for s in series if s.kind == "bar"), series[0])
    line_series = next(
        (s for s in series if s.kind == "line" and s is not bar_series),
        None,
    )
    if line_series is None and len(series) > 1:
        line_series = series[1]
    return bar_series, line_series


def build_chart_notes_text(chart: ChartBlock, currency: str = "USD") -> str:
    """Build a structured speaker-notes table preserving exact underlying chart data."""
    headers = ["Period", *[s.name for s in chart.series]]
    lines = [
        f"Chart Data: {chart.alt_text}",
        " | ".join(headers),
        " | ".join(["---"] * len(headers)),
    ]
    for idx, cat in enumerate(chart.categories):
        row_cells = [cat]
        for s in chart.series:
            raw_val = s.values[idx]
            formatted = format_by_spec(raw_val, excel_format=s.format, currency=currency)
            row_cells.append(formatted)
        lines.append(" | ".join(row_cells))

    if chart.reference_line is not None:
        ref_label = chart.reference_label or "Reference"
        line_fmt = chart.series[1].format if len(chart.series) > 1 else '0.00"x"'
        ref_val = format_by_spec(chart.reference_line, excel_format=line_fmt, currency=currency)
        lines.append(f"Reference Line: {ref_label} = {ref_val}")
    return "\n".join(lines)


def render_combo_bar_line_chart(
    chart: ChartBlock,
    colors: dict[str, str],
    font_stack: list[str],
    currency: str,
    width_in: float,
    height_in: float,
    *,
    highlight_last: bool = True,
    strict_fonts: bool = False,
) -> bytes:
    """Render a 300-DPI dual-axis bar+line combo chart sized to exact slide inches.

    Output PNG pixel dimensions match ``round(width_in * 300) x round(height_in * 300)``
    so the image can be inserted into PowerPoint at 1:1 physical dimensions with zero
    raster scaling.
    """
    configure_matplotlib_fonts(font_stack, strict=strict_fonts)

    bg_color = colors.get("background", "#FFFFFF")
    primary = colors["primary"]
    secondary = colors["secondary"]
    accent = colors["accent"]
    muted = colors["muted"]
    text_color = colors["text"]

    fig = Figure(figsize=(width_in, height_in), dpi=CHART_DPI, facecolor=bg_color)
    FigureCanvasAgg(fig)
    ax1 = fig.add_subplot(111)
    ax1.set_facecolor(bg_color)

    bar_series, line_series = _select_bar_and_line_series(chart.series)
    x_positions = list(range(len(chart.categories)))
    x_labels = [format_month_label(cat) for cat in chart.categories]

    # Primary axis bars
    bar_values = [0.0 if v is None else float(v) for v in bar_series.values]
    bars = ax1.bar(
        x_positions,
        bar_values,
        width=0.56,
        color=primary,
        edgecolor="none",
        label=bar_series.name,
        zorder=2,
    )
    if highlight_last and len(bars) > 1:
        for bar in bars[:-1]:
            bar.set_alpha(0.72)
        bars[-1].set_alpha(1.0)
    else:
        for bar in bars:
            bar.set_alpha(0.92)

    # Use five equal intervals for bars and the compact chart's secondary axis.
    locator = MaxNLocator(nbins=5, steps=[1, 1.5, 2, 2.5, 3, 4, 5, 6, 7, 8, 10])
    max_bar = max(bar_values, default=0.0)
    bar_step = locator.tick_values(0, max_bar * 1.24 if max_bar > 0 else 1.0)[1]
    ax1.set_yticks([i * bar_step for i in range(6)])
    ax1.set_ylim(0, 5 * bar_step)
    ax1.yaxis.set_major_formatter(
        FuncFormatter(lambda val, _pos: _format_axis_tick(val, bar_series.format, currency))
    )
    ax1.yaxis.grid(True, linestyle="-", linewidth=0.6, color=muted, alpha=0.25)
    ax1.set_axisbelow(True)

    is_wide = width_in >= 9.0
    tick_font_size = 9.5 if is_wide else 8.5
    if not is_wide and len(x_labels) >= 8:
        x_labels = [label.replace(" '", "\n'") for label in x_labels]

    ax1.set_xticks(x_positions)
    ax1.set_xticklabels(
        x_labels,
        fontsize=tick_font_size,
        color=muted,
        ha="center",
    )
    ax1.tick_params(axis="y", labelsize=9.5, colors=muted, length=0, pad=5)
    ax1.tick_params(axis="x", length=0, pad=5)

    ax1.spines["top"].set_visible(False)
    ax1.spines["right"].set_visible(False)
    ax1.spines["left"].set_color(muted)
    ax1.spines["left"].set_alpha(0.30)
    ax1.spines["bottom"].set_color(muted)
    ax1.spines["bottom"].set_alpha(0.45)

    handles, labels = ax1.get_legend_handles_labels()

    # Secondary axis line + optional horizontal reference line
    if line_series is not None:
        ax2 = ax1.twinx()
        valid_pairs = [
            (x, float(v))
            for x, v in zip(x_positions, line_series.values, strict=True)
            if v is not None
        ]
        if valid_pairs:
            lx, ly = zip(*valid_pairs, strict=True)
            ax2.plot(
                lx,
                ly,
                color=secondary,
                linewidth=2.5,
                marker="o",
                markersize=5.5,
                markerfacecolor=secondary,
                markeredgecolor=bg_color,
                markeredgewidth=1.2,
                label=line_series.name,
                zorder=4,
            )

        bounds_vals = [v for _, v in valid_pairs]
        if chart.reference_line is not None:
            bounds_vals.append(float(chart.reference_line))
            ref_name = chart.reference_label or "Target"
            ref_formatted = format_by_spec(
                chart.reference_line,
                excel_format=line_series.format,
                currency=currency,
            )
            ax2.axhline(
                float(chart.reference_line),
                color=accent,
                linestyle="--",
                linewidth=1.5,
                alpha=0.92,
                label=f"{ref_name} ({ref_formatted})",
                zorder=3,
            )

        if bounds_vals:
            lo, hi = min(bounds_vals), max(bounds_vals)
            lower = max(0.0, lo - (hi - lo) * 0.35) if is_wide else 0.0
            upper = max(hi * 1.10, lower + 0.5)
            if is_wide:
                ticks = MaxNLocator(nbins=5, steps=[1, 2, 3, 4, 5, 10]).tick_values(lower, upper)
            else:
                step = locator.tick_values(0, upper)[1]
                ticks = [i * step for i in range(6)]
            ax2.set_yticks(ticks)
            ax2.set_ylim(ticks[0], ticks[-1])

        ax2.yaxis.set_major_formatter(
            FuncFormatter(lambda val, _pos: _format_axis_tick(val, line_series.format, currency))
        )
        ax2.tick_params(axis="y", labelsize=9.5, colors=muted, length=0, pad=5)
        ax2.spines["top"].set_visible(False)
        ax2.spines["left"].set_visible(False)
        ax2.spines["bottom"].set_visible(False)
        ax2.spines["right"].set_color(muted)
        ax2.spines["right"].set_alpha(0.30)

        h2, l2 = ax2.get_legend_handles_labels()
        handles.extend(h2)
        labels.extend(l2)

    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.99),
        ncol=max(1, len(handles)),
        frameon=False,
        fontsize=9.5,
        labelcolor=text_color,
        handlelength=1.8,
        columnspacing=1.6,
    )

    if is_wide:
        fig.subplots_adjust(left=0.07, right=0.93, top=0.86, bottom=0.14)
    else:
        fig.subplots_adjust(left=0.125, right=0.875, top=0.86, bottom=0.13)

    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=CHART_DPI, facecolor=bg_color)
    return buf.getvalue()
