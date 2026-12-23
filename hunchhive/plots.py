"""Publication-size statistical artwork. All plotted marks and axes come from Matplotlib."""
from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
from io import BytesIO
import math
import json
from math import ceil, floor, log10
import os
from pathlib import Path
import re
import tempfile
import threading
import warnings

from .store import digest, dumps, require, schema, string

INK = "#242C30"
MUTED = "#4D5659"
COLORS = ("#126975", "#B64D2C", "#71528A", "#A57516", "#3D5591", "#477746")
_LOCK = threading.RLock()
_FONTS = ("Noto Sans CJK SC", "Source Han Sans SC", "Noto Sans SC", "Hiragino Sans GB",
          "Microsoft YaHei", "PingFang SC", "WenQuanYi Zen Hei", "Arial Unicode MS", "Heiti TC")


def name(spec, compact=False):
    return "plot-" + digest(spec)[:24] + ("-small" if compact else "") + ".svg"


def _header(value):
    # Only MathText runs inside the plotting library. External TeX execution stays disabled.
    clean = value.replace("$", r"\$")
    return re.sub(r"\\\((.*?)\\\)", lambda m: "$" + m[1] + "$", clean)


@lru_cache(maxsize=1)
def _imports():
    if not os.environ.get("MPLCONFIGDIR"):
        # Keep matplotlibrc, font caches and temp files separate from the user's configuration.
        cache = tempfile.TemporaryDirectory(prefix="hh-mpl-")
        os.environ["MPLCONFIGDIR"] = cache.name
    else:
        cache = None
    try:
        import matplotlib as mpl
        from matplotlib import font_manager
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_svg import FigureCanvasSVG
    except ImportError as exc:
        raise ValueError("统计图需要 Matplotlib 3.8 或更新版本，请在当前 Python 环境安装绘图依赖") from exc
    finally:
        if cache is not None:
            os.environ.pop("MPLCONFIGDIR", None)
    installed = {font.name for font in font_manager.fontManager.ttflist}
    cjk = next((f for f in _FONTS if f in installed), None)
    return mpl, Figure, FigureCanvasSVG, cjk, cache


def _bounds(spec):
    values = (spec["values"] if spec["type"] == "bars" else
              [v for line in spec["series"] for v in line["values"]])
    lo, hi = spec.get("y_range", (min(values + [0]), max(values + [0])))
    if lo == hi:
        hi = lo + 1
    magnitude = max(abs(lo), abs(hi))
    exponent = floor(log10(magnitude)) if magnitude else 0
    exponent = exponent if abs(exponent) > 4 else 0
    divisor = 10**exponent if exponent >= 0 else 10.0**max(-323, exponent)
    if exponent < -323:
        exponent = -323
    return divisor, exponent, (lo / divisor, hi / divisor)


def _axes(ax, bounds, ticks):
    ax.set_facecolor("white")
    for side, spine in ax.spines.items():
        spine.set_visible(side == "bottom")
        spine.set_color("#B7BEBD")
        spine.set_linewidth(.8)
    ax.set_axisbelow(True)
    ax.tick_params(axis="both", length=0, colors=MUTED, labelsize=10.5, pad=6)
    ax.set_ylim(*bounds)
    ax.yaxis.set_major_locator(ticks(nbins=5, steps=[1, 2, 2.5, 5, 10]))
    ax.grid(visible=True, axis="y", color="#DEE4E3", linewidth=.66)
    if bounds[0] < 0 < bounds[1]:
        ax.axhline(0, color="#A9B3B3", linewidth=.8)


def _lines(plot, spec, divisor, bounds, compact, ticks):
    panels, styles, legend = OrderedDict(), {}, {}
    for s in spec["series"]:
        panels.setdefault(s.get("panel", ""), []).append(s)
        styles.setdefault(s["name"], len(styles))
    count = len(panels)
    cols = 1 if compact or count == 1 else 2
    rows = ceil(count/cols)
    axes = plot.subplots(rows, cols, squeeze=False)
    plot.subplots_adjust(left=.105 if compact else .08, right=.975, bottom=.15/rows,
                         top=1 - (.27 if any(panels) else .18)/rows,
                         wspace=.23, hspace=.47)
    if count % cols:
        axes[-1, -1].remove()
    labels = [_header(x) for x in spec["labels"]]
    for i, (panel, lines) in enumerate(panels.items()):
        ax = axes.flat[i]
        _axes(ax, bounds, ticks)
        if panel:
            ax.set_title(_header(panel), loc="left", pad=10, fontsize=12.5, color=INK)
        for s in lines:
            idx = styles[s["name"]]
            ys = [v/divisor for v in s["values"]]
            color = COLORS[idx % len(COLORS)]
            artist, = ax.plot(range(len(ys)), ys, color=color, lw=2,
                              marker=("o", "o", "D", "s", "^", "P")[idx % 6], ms=5.4,
                              markeredgecolor=color, markeredgewidth=1.45,
                              markerfacecolor="white" if idx % 2 else color,
                              linestyle=(0, (4, 2.1)) if idx % 2 else "-",
                              solid_capstyle="round", clip_on=False, label=_header(s["name"]))
            artist.set_gid(f"series-{i}-{idx}")
            legend[s["name"]] = artist
        ax.set_xlim(-.16, max(.16, len(labels)-.84))
        step = max(1, ceil(len(labels)/(6 if cols == 2 else 9)))
        ax.set_xticks(range(0, len(labels), step), labels[::step])
    if spec.get("x_label"):
        plot.supxlabel(_header(spec["x_label"]), y=.008, fontsize=11, color=INK)
    return list(legend.values())


def _bars(plot, spec, divisor, bounds, compact, ticks):
    ax = plot.subplots()
    plot.subplots_adjust(left=.13 if compact else .10, right=.985, bottom=.145, top=.81)
    _axes(ax, bounds, ticks)
    groups = spec.get("groups", spec["labels"])
    categories = spec.get("categories")
    axis_keys = list(dict.fromkeys(groups)) if categories else groups
    names = list(dict.fromkeys(categories)) if categories else [""]
    band = min(.70, .36 * len(names) + .13)
    width = band / len(names)
    colors, legend = {}, []
    for index, raw in enumerate(spec["values"]):
        cat = categories[index] if categories else ""
        j = names.index(cat)
        x = (axis_keys.index(groups[index]) if categories else index) + width*(j-(len(names)-1)/2)
        y = raw/divisor
        bar = ax.bar(x, y, width=width*.86, color=COLORS[j % len(COLORS)],
                     linewidth=0, label=_header(cat)).patches[0]
        bar.set_gid(f"bar-{index}")
        bar.set_label(_header(cat))
        if cat and cat not in colors:
            colors[cat] = j
            legend.append(bar)
        if len(groups) <= 20:
            inside = abs(y) > .22*(bounds[1]-bounds[0])
            offset = (1 if y >= 0 else -1) * (-7 if inside else 4)
            if y == 0 and bounds[1] == 0:
                offset = -4
            ax.annotate(f"{raw:g}", (x, y), xytext=(0, offset), textcoords="offset points",
                        ha="center", va="top" if offset < 0 else "bottom",
                        color="white" if inside else INK, fontsize=11.6,
                        fontweight=600, annotation_clip=False)
    ax.set_xlim(-.54, len(axis_keys)-.46)
    ax.set_xticks(range(len(axis_keys)), [_header(x) for x in axis_keys])
    ax.tick_params(axis="x", labelsize=11.5, pad=9)
    return legend


def check_xy(spec):
    def number(n):
        return type(n) in (int, float) and abs(n) < 1e200 and math.isfinite(n)

    def vector(v):
        require(isinstance(v, list) and 0 < len(v) <= 50000 and all(number(x) for x in v), "需要非空有限数列")

    def pair(v, *, ordered=False):
        vector(v)
        require(len(v) == 2 and (not ordered or v[0] < v[1]), "坐标或范围错误")

    string(spec["x_label"], "横轴", 120)
    string(spec["y_label"], "纵轴", 120)
    pair(spec["y_range"], ordered=True)
    if "y_ticks" in spec:
        vector(spec["y_ticks"])
    panels = spec["panels"]
    require(isinstance(panels, list) and 0 < len(panels) <= 12, "需要 1 至 12 个分面")
    for panel in panels:
        schema(panel, "title x_range series", "x_ticks")
        require(isinstance(panel["title"], str), "请提供分面标题")
        pair(panel["x_range"], ordered=True)
        if "x_ticks" in panel:
            vector(panel["x_ticks"])
        require(isinstance(panel["series"], list) and 0 < len(panel["series"]) <= 32, "系列数量错误")
        for line in panel["series"]:
            schema(line, "name x values", "color label_at mode lower upper")
            string(line["name"])
            for key in ("x", "values"):
                vector(line[key])
            require(len(line["x"]) == len(line["values"]), "横纵坐标数量不一致")
            if "label_at" in line:
                pair(line["label_at"])
            if "color" in line:
                require(isinstance(line["color"], str) and re.fullmatch("#[0-9a-fA-F]{6}", line["color"]),
                        "需要六位十六进制颜色")
            require(line.get("mode", "line") in ("line", "points"), "未知序列类型")
            if "lower" in line or "upper" in line:
                for key in ("lower", "upper"):
                    vector(line.get(key))
                    require(len(line[key]) == len(line["x"]), "区间长度无效")
                require(all(a <= b <= c for a, b, c in zip(line["lower"], line["values"], line["upper"])),
                        "区间次序无效")


def _xy(plot, spec, compact):
    # The source coordinates are not in general equidistant or shared across series.
    n = len(spec["panels"])
    cols = 1 if compact or n == 1 else 2
    rows = ceil(n/cols)
    plot.set_size_inches(4.65 if compact else 7.6 if cols == 2 else 6.0, rows * (3.16 if compact else 2.95))
    axs = plot.subplots(rows, cols, squeeze=False)
    plot.subplots_adjust(left=.146 if compact else .107, bottom=.185/rows, right=.966,
                         top=1-.085/rows, wspace=.33, hspace=.48)
    if n % cols:
        axs[-1, -1].remove()
    for i, panel in enumerate(spec["panels"]):
        ax = axs.flat[i]
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        for spine in ax.spines.values():
            spine.set_linewidth(.7)
            spine.set_color("#282828")
        ax.tick_params(direction="in", length=3, width=.65, pad=4, colors="#262626", labelsize=10)
        ax.grid(False)
        if "x_ticks" in panel:
            ax.set_xticks(panel["x_ticks"])
        if "y_ticks" in spec:
            ax.set_yticks(spec["y_ticks"])
        ax.set_xlim(*panel["x_range"])
        ax.set_ylim(*spec["y_range"])
        label = panel["title"] or spec["y_label"]
        ax.set_ylabel(_header(label), fontsize=11.4, labelpad=4)
        ax.set_xlabel(_header(spec["x_label"]), fontsize=11.4, labelpad=4)
        legend = []
        for j, line in enumerate(panel["series"]):
            options = dict(color=line.get("color", COLORS[j%len(COLORS)]), label=_header(line["name"]))
            if line.get("mode") == "points":
                if "lower" in line:
                    ax.vlines(line["x"], line["lower"], line["upper"], colors=options["color"],
                              alpha=.30, linewidth=1.7)
                artist, = ax.plot(line["x"], line["values"], linestyle="none", marker=".", ms=5, **options)
            else:
                artist, = ax.plot(line["x"], line["values"], lw=1.25, solid_capstyle="butt",
                                   solid_joinstyle="round", **options)
            artist.set_gid(f"series-{i}-{j}")
            if "label_at" in line:
                ax.text(*line["label_at"], _header(line["name"]), ha="left", va="bottom",
                        fontsize=11.4, color="#161616")
            elif len(panel["series"]) > 1:
                legend.append(artist)
        if legend:
            ax.legend(handles=legend, loc="best", fontsize=10, borderpad=.24,
                      labelspacing=.26, handlelength=2, frameon=False)
    return []


def _build(spec, compact):
    mpl, Figure, Canvas, cjk, _ = _imports()
    from matplotlib.ticker import MaxNLocator
    bars = spec["type"] == "bars"
    xy = spec["type"] == "xy"
    if not xy:
        divisor, exponent, bounds = _bounds(spec)
    panels = 1 if bars or xy else len(set(s.get("panel", "") for s in spec["series"]))
    rows = panels if compact else ceil(panels/2)
    config = {
        "svg.fonttype": "path" if cjk else "none", "svg.hashsalt": digest(spec)[:32],
        "text.usetex": False, "mathtext.fontset": "cm",
        "font.family": ["DejaVu Sans"] + ([cjk] if cjk else ["sans-serif"]),
        "text.color": INK, "axes.unicode_minus": True, "axes.formatter.use_locale": False,
        "path.simplify": False, "savefig.transparent": False,
    }
    if xy and spec.get("typography") == "serif":
        config["font.family"] = ["STIXGeneral"] + ([cjk] if cjk else ["serif"])
    with mpl.rc_context(rc=config):
        plot = Figure(figsize=(4.9 if compact else 7.4, 3.76 + (rows-1)*3.25), dpi=120, facecolor="white")
        canvas = Canvas(plot)
        if xy:
            _xy(plot, spec, compact)
        else:
            artists = (_bars if bars else _lines)(plot, spec, divisor, bounds, compact, MaxNLocator)
            units = _header(spec["unit"]) + (rf"  ($\times 10^{{{exponent}}}$)" if exponent else "")
            plot.text(.016, .956, units, va="top", ha="left", fontsize=11.4, color=INK, parse_math=True,
                      fontfamily=cjk if cjk and "$" in units else None)
            if artists:
                plot.legend(artists, [x.get_label() for x in artists], loc="upper right",
                            bbox_to_anchor=(.986, .973), borderaxespad=0, fontsize=10.7,
                            frameon=False, ncols=min(3, len(artists)), columnspacing=1.35,
                            handlelength=1.9 if not bars else 1.25, handletextpad=.56)
        sink = BytesIO()
        try:
            canvas.print_svg(sink, metadata={"Date": None, "Title": spec["title"], "Creator": "HunchHive / Matplotlib"})
        finally:
            plot.clear()
        data = sink.getvalue()
        if not cjk:
            # Keep actual Unicode text when the machine exporting the SVG lacks a CJK font.
            data = data.replace(b"<style type=\"text/css\">",
                                b'<style type="text/css">text{font-family:"DejaVu Sans","Noto Sans CJK SC","PingFang SC",sans-serif}')
        return data


@lru_cache(maxsize=12)
def _cached(key, compact):
    with _LOCK, warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Glyph .* missing from font")
        return _build(json.loads(key), compact)


def svg(spec, *, compact=False):
    return _cached(dumps(spec), compact)


def assets(cards, dest: Path):
    for card in cards:
        for spec in card["figures"]:
            if spec["type"] in ("lines", "bars", "xy"):
                for compact in (False, True):
                    (dest / name(spec, compact)).write_bytes(svg(spec, compact=compact))
