"""Validate plain-text research cards and publish a portable, static reading copy."""

from .typeset import EQUATIONS, library, outside_math
from . import plots
from datetime import datetime
from hashlib import file_digest, sha256
from html import escape
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import urlsplit

_ASSETS = Path(__file__).with_name("catalog_assets")
_KIND = {"conjecture": "猜想", "invention": "技术发明"}
_STATUS = {"historical": "历史研究重构", "candidate": "候选", "endorsed": "已认可", "finding": "发现"}
_PROVENANCE = {"data": "数据", "inputs": "输入", "method": "方法", "outputs": "输出"}
_SECTIONS = {"outcome": "进展", "prologue": "", "experiment": "实验支持",
             "experimental_claim": "实验子主张", "appendix": "附录"}
_CITATION = re.compile(r"\[([0-9]+)\]")
_FIGURE_FIELDS = {"xy": "panels x_label y_label y_range", "bars": "labels values unit", "lines": "labels series unit",
                  "flow": "nodes", "table": "headers rows",
                  "branch": "input bypass steps sum equation"}
_FIGURE_OPTIONS = {"xy": ("y_ticks", "typography"), "branch": ("projection", "after", "dimension_note"), "lines": ("x_label", "y_range"),
                   "bars": ("y_range", "groups", "categories")}
_MATRIX_SHAPES = {"matrix": (6, 5), "wide": (6, 2), "tall": (2, 5)}


def _check(condition, path, reason):
    if not condition:
        raise ValueError(f"{path} {reason}")


def _record(value, fields, path, optional=()):
    _check(isinstance(value, dict), path, "须为对象")
    keys = set(fields.split())
    missing = keys.difference(value)
    _check(not missing, path, "缺少字段 " + ", ".join(sorted(missing)))
    unknown = value.keys() - keys.union(optional)
    _check(not unknown, path, "包含未定义字段 " + ", ".join(sorted(map(str, unknown))))


def _text(value, path, *, blank=False):
    _check(isinstance(value, str) and (blank or value.strip()), path, "须为文本" if blank else "须为非空文本")
    _check(not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value),
           path, "含无效字符")


def _array(value, path, *, empty=False):
    _check(isinstance(value, list) and (empty or value), path, "须为列表" if empty else "须为非空列表")
    return enumerate(value)


def _url(value, path):
    _text(value, path)
    try:
        parts = urlsplit(value)
        valid = (parts.scheme == "https" and parts.hostname and parts.username is None
                 and parts.port != 0 and not re.search(r'[\s\\<>"\x00-\x1f]', value)
                 and "%" not in parts.netloc)
    except ValueError:
        valid = False
    _check(valid, path, "须为不带用户信息的 HTTPS 链接")


def _operation(step, path):
    _record(step, "op label", path, ("size", "result"))
    op = step["op"]
    _check(isinstance(op, str) and op in (*_MATRIX_SHAPES, "kernel", "relu", "function", "scale"),
           path + ".op", "未知运算")
    _check(("size" in step) == (op in _MATRIX_SHAPES), path, "矩阵须标注 size，其他运算不填")
    for key in step.keys() - {"op"}:
        _text(step[key], path + "." + key)


def _figure(fig, path, placements, prose):
    _check(isinstance(fig, dict), path, "须为对象")
    kind = fig.get("type")
    _check(isinstance(kind, str) and kind in _FIGURE_FIELDS, path + ".type", "图表类型无效")
    _record(fig, "type title caption placement " + _FIGURE_FIELDS[kind], path, (*_FIGURE_OPTIONS.get(kind, ()), "original"))
    _text(fig["title"], path + ".title")
    prose(fig["caption"], path + ".caption")
    pos = fig["placement"]
    _text(pos, path + ".placement")
    _check(pos in placements, path + ".placement", "找不到对应的图表位置")

    def strings(items, name, blank=False):
        for i, item in _array(items, name):
            _text(item, f"{name}[{i}]", blank=blank)

    if "original" in fig:
        original = fig["original"]
        _record(original, "key credit url", path + ".original", ("caption", "width"))
        _check(isinstance(original["key"], str) and re.fullmatch("[a-z0-9-]{1,64}", original["key"]),
               path + ".original.key", "原图名称无效")
        _url(original["url"], path + ".original.url")
        _text(original["credit"], path + ".original.credit")
        if "caption" in original:
            prose(original["caption"], path + ".original.caption")
        if "width" in original:
            _check(original["width"] in ("small", "normal", "wide"), path, "原图栏宽无效")
    if kind == "xy":
        plots.check_xy(fig)
        _check(fig.get("typography", "sans") in ("serif", "sans"), path, "字体选择无效")
    elif kind == "branch":
        for key in ("input", "bypass", "sum", "equation"):
            _text(fig[key], path + "." + key)
        if "dimension_note" in fig:
            _text(fig["dimension_note"], path + ".dimension_note")
        for j, step in _array(fig["steps"], path + ".steps"):
            _check(j < 3, path + ".steps", "至多三个运算")
            _operation(step, f"{path}.steps[{j}]")
        for key in ("projection", "after"):
            if key in fig:
                _operation(fig[key], path + "." + key)
                _check("result" not in fig[key], path + "." + key, "只有 steps 可标注 result")
    elif kind == "table":
        strings(fig["headers"], path + ".headers")
        for j, row in _array(fig["rows"], path + ".rows"):
            strings(row, f"{path}.rows[{j}]", blank=True)
            _check(len(row) == len(fig["headers"]), path, "行与表头列数不符")
    elif kind == "flow":
        strings(fig["nodes"], path + ".nodes")
    else:
        strings(fig["labels"], path + ".labels")
        _text(fig["unit"], path + ".unit", blank=True)
        series = fig["series"] if kind == "lines" else [fig]
        if "groups" in fig or "categories" in fig:
            for k in ("groups", "categories"):
                _check(k in fig, path, "柱状图组名和类别需同时给出")
                strings(fig[k], path + "." + k)
                _check(len(fig[k]) == len(fig["labels"]), path, "组名和类别长度必须与标签一致")
            _check(len(set(zip(fig["groups"], fig["categories"]))) == len(fig["labels"]),
                   path, "同一分组内的类别不应重复")
        if "x_label" in fig:
            _text(fig["x_label"], path + ".x_label")
        if "y_range" in fig:
            bounds = fig["y_range"]
            _check(isinstance(bounds, list) and len(bounds) == 2
                   and all(type(v) in (int, float) and abs(v) <= sys.float_info.max for v in bounds)
                   and bounds[0] < bounds[1], path + ".y_range", "须为递增的两个有限数")
            if kind == "bars":
                _check(bounds[0] <= 0 <= bounds[1], path + ".y_range", "柱状图须包含零点")
        for j, line in _array(series, path + ".series"):
            name = path
            if kind == "lines":
                name += f".series[{j}]"
                _record(line, "name values", name, ("panel",))
                _check(("panel" in line) == ("panel" in series[0]), name, "分面须覆盖全部系列")
                if "panel" in line:
                    _text(line["panel"], name + ".panel")
                _text(line["name"], name + ".name")
            for i, value in _array(line["values"], name + ".values"):
                _check(type(value) in (int, float) and abs(value) <= sys.float_info.max,
                       f"{name}.values[{i}]", "须为有限数")
                if "y_range" in fig:
                    _check(bounds[0] <= value <= bounds[1], path + ".y_range", "须包含全部数值")
            _check(len(line["values"]) == len(fig["labels"]), name, "数值与标签数量不符")


def _block(value):
    if isinstance(value, dict):
        return value
    return {"body": [value] if isinstance(value, str) else value}


def validate_card(card: dict) -> None:
    """Raise ValueError at the first invalid field, before creating any output."""
    _record(card, "id chapter title kind status significance summary evidence limitations "
            "followups references data disclosure figures", "card", (*_SECTIONS, "article_title", "followup_intro", "confidence"))
    if "article_title" in card:
        _text(card["article_title"], "article_title")
    for key in ("id", "chapter", "title", "kind", "status"):
        _text(card[key], key)
    _check(re.fullmatch(r"HH-[0-9]{3,32}", card["id"]), "id", "须为 HH- 加至少三位数字")
    _check(card["kind"] in _KIND, "kind", "类型无效")
    _check(card["status"] in _STATUS, "status", "状态无效")
    optional = {"evidence": ("provenance",), "data": ("links",)}
    for key, fields in (("references", "text url"), ("data", "title body url"),
                        ("evidence", "title body"), ("followups", "question body")):
        for i, item in _array(card[key], key, empty=True):
            path = f"{key}[{i}]"
            _record(item, fields, path, optional.get(key, ()))
            if "url" in item:
                _url(item["url"], path + ".url")
            for field in ("title", "text", "question"):
                if field in item:
                    _text(item[field], path + "." + field)
            if "links" in item:
                for j, link in _array(item["links"], path + ".links"):
                    locator = f"{path}.links[{j}]"
                    _record(link, "title url", locator)
                    _text(link["title"], locator + ".title")
                    _url(link["url"], locator + ".url")

    def prose(value, path, blank=False):
        _text(value, path, blank=blank)
        for number in _CITATION.findall(EQUATIONS.sub("", value)):
            _check(not number.startswith("0") and len(number) <= len(str(len(card["references"])))
                   and int(number) <= len(card["references"]), path, "引文编号没有对应的参考文献")

    prose(card["significance"], "significance")
    if "confidence" in card:
        confidence = card["confidence"]
        _record(confidence, "support uncertainty", "confidence")
        for key in ("support","uncertainty"):
            prose(confidence[key], "confidence."+key)
        parts = [card["significance"], confidence["support"], confidence["uncertainty"]]
        _check(len({s.strip() for s in parts}) == 3, "confidence", "请分开说明意义、证据支持程度和不确定性")
    if "followup_intro" in card:
        _check(bool(card["followups"]), "followup_intro", "引导段须与后续问题对应")
        prose(card["followup_intro"], "followup_intro")
    prose(card["disclosure"], "disclosure", blank=True)
    for key in ("summary", "limitations"):
        for i, paragraph in _array(card[key], key, empty=key == "limitations"):
            prose(paragraph, f"{key}[{i}]")

    def check_block(item, path):
        for j, paragraph in _array(item["body"], path + ".body"):
            prose(paragraph, f"{path}.body[{j}]")
        if "provenance" in item:
            sources = item["provenance"]
            _record(sources, "", path + ".provenance", _PROVENANCE)
            for key, value in sources.items():
                field = f"{path}.provenance.{key}"
                if isinstance(value, str):
                    prose(value, field)
                else:
                    for j, line in _array(value, field):
                        prose(line, f"{field}[{j}]")

    placements = {"summary"}
    for i, item in enumerate(card["evidence"]):
        check_block(item, f"evidence[{i}]")
        placements.add(f"evidence:{i}")
    for key in _SECTIONS:
        if key in card:
            block = _block(card[key])
            _record(block, "body", key, ("title", "provenance"))
            if "title" in block:
                _text(block["title"], key + ".title")
            check_block(block, key)
            placements.add(key)
    for key in ("followups", "data"):
        for i, item in enumerate(card[key]):
            prose(item["body"], f"{key}[{i}].body")
    for i, fig in _array(card["figures"], "figures", empty=True):
        _figure(fig, f"figures[{i}]", placements, prose)


def _roman(n):
    if n > 3999:
        return str(n)
    result = ""
    for value, char in ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"),
                        (100, "C"), (90, "XC"), (50, "L"), (40, "XL"),
                        (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        repeat, n = divmod(n, value)
        result += char * repeat
    return result


def _table(headers, rows, *, caption=""):
    head = "".join(f'<th scope="col">{escape(cell)}</th>' for cell in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(cell)}</td>" for cell in row)
                   + "</tr>" for row in rows)
    label = f"<caption>{escape(caption)}</caption>" if caption else ""
    return f'<table>{label}<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _label_width(value):
    return sum(2 if unicodedata.east_asian_width(c) in "FW" else 1 for c in value)


def _diagram_text(x, y, value, room, size=18):
    # Labels are text only. Keep variable letters italic, operators and digits upright.
    spans = []
    for part in re.split(r"([₀-₉]+|[A-Za-z]+)", value):
        if re.fullmatch("[₀-₉]+", part):
            digits = "".join(str(unicodedata.digit(c)) for c in part)
            spans.append(f'<tspan baseline-shift="-23%" font-size="72%">{digits}</tspan>')
        elif re.fullmatch("[A-Za-z]{1,2}", part):
            spans.append(f'<tspan font-style="italic">{part}</tspan>')
        else:
            spans.append(escape(part))
    fit = (f' textLength="{room}" lengthAdjust="spacingAndGlyphs"'
           if size * _label_width(value) > 2 * room else "")
    return (f'<text x="{x}" y="{y}" text-anchor="middle" font-size="{size}"{fit}>'
            + "".join(spans) + '</text>')


def _glyph(step, x, y):
    op, label = step["op"], step["label"]
    if op in _MATRIX_SHAPES:
        cols, rows = _MATRIX_SHAPES[op]
        w, h = cols * 11, rows * 11
        grid = "".join(f"M{i*11} 0v{h}" for i in range(1, cols))
        grid += "".join(f"M0 {j*11}h{w}" for j in range(1, rows))
        shape = (f'<g transform="translate({-w/2} {-h/2})">'
                 f'<rect width="{w}" height="{h}"/><path class="grid" d="{grid}"/></g>'
                 + _diagram_text(0, -36, label, 76, 21)
                 + _diagram_text(0, 50, step["size"], 84))
    elif op == "scale":
        shape = '<circle r="23"/>' + _diagram_text(0, 6, label, 38, 20)
    else:
        if op == "kernel":
            shape = ('<path d="M-12 -25h39v39h-39zM-19 -19h39v39h-39z"/>'
                     '<path d="M-26 -13h39v39h-39z"/>'
                     '<path class="grid" d="M-13 -13v39M0 -13v39M-26 0h39M-26 13h39"/>')
        elif op == "relu":
            shape = ('<path class="axis" d="M-22 10H22M-6 -22V22"/>'
                     '<path class="ramp" d="M-22 10H-6L21 -17"/>')
        else:
            shape = '<circle r="23"/>' + _diagram_text(0, 7, "f", 32, 25)
        shape += _diagram_text(0, 51, label, 89, 17)
    return f'<g transform="translate({x} {y})">{shape}</g>'


def _branch(fig):
    """Two paths, one addition. Local arrowheads also work in a cloned zoom figure."""
    def describe(step):
        return " ".join(step[k] for k in ("label", "size", "result") if k in step)

    base = fig["bypass"]
    if "projection" in fig:
        base = describe(fig["projection"]) + " → " + base
    steps = " → ".join(map(describe, fig["steps"]))
    alt = f'{fig["title"]}。输入 {fig["input"]} 分两路。上路 {base}。下路 {steps}。逐元素相加得 {fig["sum"]}。'
    if "after" in fig:
        alt += "再经 " + describe(fig["after"]) + "。"
    alt += fig.get("dimension_note", "") + " " + fig["equation"]
    extra = 28 if fig.get("dimension_note") else 0

    def arrow(start, end, y, label=""):
        tip = f'M{end} {y}l-9 -4.5v9z'
        note = _diagram_text((start+end)/2, y-12, label, end-start+8, 19) if label else ""
        return (f'<path class="wire" d="M{start} {y}H{end-6}"/>'
                f'<path class="tip" d="{tip}"/>' + note)

    top = 65 if "projection" in fig else 41
    y = 188 if "projection" in fig else 118
    fork, join = 48, 404 if "after" in fig else 466
    mid = (fork + join) // 2
    parts = [f'<svg class="branch" role="img" aria-label="{escape(alt)}" viewBox="0 0 540 {y+123+extra}">',
             f'<title>{escape(fig["title"])}</title>',
             _diagram_text(15, y+7, fig["input"], 28, 25),
             f'<path class="wire" d="M32 {y}H{fork}"/>',
             '<g class="bypass">',
             f'<path class="wire" d="M{fork} {y}V{top+16}q0 -16 16 -16"/>']
    start = fork + 16
    if "projection" in fig:
        parts.extend([arrow(start, mid-42, top), _glyph(fig["projection"], mid, top)])
        start = mid + 42
    parts.extend([_diagram_text((start+join-16)/2, top-13, fig["bypass"], join-start-22, 19),
                  f'<path class="wire" d="M{start} {top}H{join-16}q16 0 16 16V{y-26}"/>',
                  f'<path class="tip" d="M{join} {y-20}l-5 -10h10z"/></g>',
                  '<g class="transform">'])
    start, result = fork, ""
    for i, step in enumerate(fig["steps"], 1):
        x = fork + round((join-fork-12) * i / (len(fig["steps"])+1))
        gap = {"wide": 40, "matrix": 40, "tall": 19, "kernel": 33}.get(step["op"], 29)
        parts.extend([arrow(start, x-gap, y, result), _glyph(step, x, y)])
        start, result = x+gap, step.get("result", "")
    exit_gap = 40 if "after" in fig and fig["after"]["op"] in _MATRIX_SHAPES else 29
    parts.extend([arrow(start, join-20, y, result), '</g>',
                  f'<circle class="tip" cx="{fork}" cy="{y}" r="4.5"/>',
                  f'<circle cx="{join}" cy="{y}" r="16"/>',
                  f'<path class="wire" d="M{join-8} {y}h16M{join} {y-8}v16"/>',
                  arrow(join+16, 490-exit_gap if "after" in fig else 531, y, fig["sum"])])
    if "after" in fig:
        parts.extend([_glyph(fig["after"], 490, y), arrow(490+exit_gap, 539, y)])
    if extra:
        parts.append(_diagram_text(270, y+81, fig["dimension_note"], 506, 17))
        y += extra
    parts.extend([f'<path class="rule" d="M12 {y+73}H528"/>',
                  _diagram_text(270, y+108, fig["equation"], 508, 23), '</svg>'])
    return "".join(parts)


def _chart(fig):
    if fig["type"] == "xy":
        head = ["分面", "系列", fig["x_label"], fig["y_label"]]
        rows = [[p["title"], s["name"], str(x), str(y)]
                for p in fig["panels"] for s in p["series"] for x, y in zip(s["x"], s["values"])]
    else:
        series = [{"name": "数值", "values": fig["values"]}] if fig["type"] == "bars" else fig["series"]
        head = [fig.get("x_label", "项目")] + [" ".join(filter(None, (s.get("panel"), s["name"]))) for s in series]
        rows = [[label] + [str(s["values"][i]) for s in series] for i, label in enumerate(fig["labels"])]
    return (f'<picture class="stat"><source media="(max-width: 650px)" srcset="assets/{plots.name(fig, True)}">'
            f'<img alt="{escape(fig["title"])}" src="assets/{plots.name(fig)}"></picture>'
            '<details class="numbers"><summary>查看数值</summary>'
            '<div class="numbers-scroll" role="region" aria-label="绘图数值" tabindex="0">'
            + _table(head, rows, caption=f"绘图数值（{len(rows)} 行）") + '</div></details>')


def _figure_html(fig, n, cite):
    kind = fig["type"]
    caption = fig["caption"]
    credit = ""
    if "_original" in fig:
        src = fig["original"]
        caption = src.get("caption", caption)
        credit = '<span class="credit">' + _external(src["url"], src["credit"]) + '</span>'
        content = (f'<img class="original {src.get("width", "normal")}" '
                   f'src="assets/{fig["_original"]}" alt="{escape(fig["title"])}">')
    elif kind == "branch":
        content = _branch(fig)
    elif kind == "flow":
        content = '<ol class="flow">' + "".join(f"<li>{escape(s)}</li>" for s in fig["nodes"]) + "</ol>"
    elif kind == "table":
        content = _table(fig["headers"], fig["rows"])
    else:
        content = _chart(fig)
    return (f'<figure><div class="plate"><div class="drawing" tabindex="0">{content}</div>'
            f'<button class="enlarge js" aria-label="放大图 {n}" aria-haspopup="dialog">＋</button></div>'
            f'<figcaption><strong>图 {n}</strong><div><b>{escape(fig["title"])}</b>　{cite(caption)}{credit}</div></figcaption></figure>')


def _page(title, body, chapters, timestamp, chapter=0, entry="", recorded=""):
    trail = ""
    if chapter:
        links = "".join(f'<a href="chapter-{i}.html" aria-current="{str(i==chapter).lower()}">{_roman(i)}　{escape(name)}</a>'
                        for i, name in enumerate(chapters, 1))
        trail = (f'<details class="chooser"><summary>第 {_roman(chapter)} 章</summary>'
                 f'<nav aria-label="切换章节">{links}</nav></details>')
    if entry:
        trail += f"<span>{entry}</span>"
    label = "导出时间 " if recorded else ""
    exported = f" · {label}{escape(timestamp)}" if timestamp else ""
    record = f"<p>项目记录时间 {escape(recorded)}</p>" if recorded else ""
    return f"""<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self'; style-src 'self'; script-src 'self'; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer">
<title>{escape(title)}{' · HunchHive' if title != 'HunchHive' else ''}</title>
<link rel="icon" href="assets/mark.svg">
<link rel="stylesheet" href="assets/reader.css">
<script defer src="assets/search.js"></script>
<script defer src="assets/reader.js"></script>
</head><body id="top">
<a class="skip" href="#main">跳到正文</a>
<header>
<a class="brand" href="index.html"><img src="assets/mark.svg" width="19" height="20" alt="">HunchHive</a>
<nav class="trail" aria-label="所在位置"><a href="index.html">目录 I</a>{trail}</nav>
<button class="search js" aria-haspopup="dialog">搜索全部条目</button>
</header>
{body}
<footer><a href="index.html">HunchHive　/　目录 I</a>
<div class="snapshot"><p><!-- snapshot -->{exported}</p>{record}
<p>状态以导出时为准。来源撤回后，相关条目的状态可能失效。</p></div>
<a href="#top">回到顶部</a></footer>
<dialog id="search" aria-label="搜索全部条目">
<div class="query"><button aria-label="关闭搜索">×</button><input type="search" placeholder="搜索标题、正文或编号" aria-label="搜索标题、正文或编号"></div>
<p role="status"></p><ol></ol>
</dialog>
</body></html>"""


def _art():
    return ('<div class="art"><div class="kaleidoscope"></div>'
            '<button class="motion js" aria-label="暂停动画"></button></div>')


SECTIONS = {"new": "新研究提案", "history": "历史重要研究的回归测试"}


def _category(card):
    return "history" if card["status"] == "historical" else "new"


def _address(card):
    return card.get("_address", card["id"])


def _description(card):
    status = _STATUS[card["status"]]
    if card["status"] != "historical":
        status = SECTIONS["new"] + " · " + status
    return f'{status}　·　{_KIND[card["kind"]]}　·　{card["id"]}'


def _list(cards, *, compact=False):
    rows = []
    for i, card in enumerate(cards, 1):
        lead = card["summary"][0]
        if compact:
            lead = re.split(r"(?<=[。？！])", lead, maxsplit=1)[0]
        brief = outside_math(lead, lambda t: _CITATION.sub("", t))
        rows.append(f"""<li><a href="{_address(card)}.html"><span>{_roman(i)}</span><div>
<h2>{escape(card['title'])}</h2><small>{_description(card)}</small>
<p>{escape(brief)}</p></div></a></li>""")
    return '<ol class="entries">' + "".join(rows) + '</ol>'


def _index(title, chapters):
    groups = {section: [] for section in SECTIONS}
    for i, (name, group) in enumerate(chapters.items(), 1):
        groups[_category(group[0])].append((i, name, group))
    counts = {k: sum(len(g) for _, _, g in v) for k, v in groups.items()}
    directory = []
    for key, label in SECTIONS.items():
        directory.append(f'<section class="collection" id="{key}"><h2>{label}'
                         f'<span>{counts[key]} 项</span></h2>')
        if not groups[key]:
            text = "本辑暂无推荐条目。" if key == "new" else "本辑未收录历史研究。"
            directory.append(f'<p class="empty">{text}</p>')
        else:
            for i, name, group in groups[key]:
                directory.append(f'<a class="chapter" href="chapter-{i}.html"><div>'
                                 f'<p class="label">第 {_roman(i)} 章</p><h2>{escape(name)}</h2></div>'
                                 '</a>')
                if len(groups[key]) == 1:
                    directory.append(_list(group, compact=True))
        directory.append("</section>")
    return f"""<main class="directory" id="main">
<div class="cover">{_art()}<div><p class="label">目录 I</p><h1>{escape(title)}</h1>
<p class="label"><a href="#new">新提案 {counts['new']}</a>　·　<a href="#history">历史回归 {counts['history']}</a></p></div></div>
<nav aria-label="章节">{"".join(directory)}</nav></main>"""


def _pager(items, index, name):
    def link(offset, rel, text):
        i = index + offset
        if not 0 <= i < len(items):
            return ""
        path, title = items[i]
        return f'<a rel="{rel}" href="{path}.html" title="{escape(title)}">{text}</a>'

    return ('<nav class="pager" aria-label="前后翻页">'
            + link(-1, "prev", "上一" + name) + link(1, "next", "下一" + name) + '</nav>')


def _external(url, text):
    return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(text)}</a>'


def _headline(title):
    # Prefer a natural clause boundary when both halves carry comparable weight.
    parts = re.split(r"(?<=[，。！？；：])(?=.)", title)
    if len(parts) != 2 or min(map(len, parts)) * 3 < len(title) or EQUATIONS.search(title):
        return escape(title)

    def clause(part):
        # On narrow pages, keep a short noun phrase after 的 together.
        prefix, sep, tail = part.rpartition("的")
        if len(prefix) >= 4 and re.fullmatch(r"[\u4e00-\u9fff]{4,8}", tail):
            return f'<span>{escape(prefix + sep)}</span><span>{escape(tail)}</span>'
        return escape(part)

    return "".join(f"<span>{clause(part)}</span>" for part in parts)


def _entry(card, n, chapter, pager, timestamp, related, identifier):
    citations = {}

    def cite(text):
        def anchor(match):
            number = match[1]
            citations[number] = citations.get(number, 0) + 1
            ref = escape(card["references"][int(number) - 1]["text"])
            return (f'<sup><a id="cite-{number}-{citations[number]}" href="#ref-{number}" '
                    f'title="{ref}" aria-label="参考文献 {number}">{number}</a></sup>')
        # Adjacent numeric references form a single, comma-separated run.
        def annotate(part):
            safe = re.sub(r"(\[[0-9]+\])[ \t]+(?=\[[0-9]+\])", r"\1", part)
            return _CITATION.sub(anchor, safe)
        return outside_math(escape(text), annotate)

    figures = {}
    for fig in card["figures"]:
        figures.setdefault(fig["placement"], []).append(fig)
    fig_count = 0

    def prose(paragraphs, placement=None):
        nonlocal fig_count
        html = "".join(f"<p>{cite(p)}</p>" for p in paragraphs)
        for fig in figures.get(placement, []):
            fig_count += 1
            html += _figure_html(fig, fig_count, cite)
        return html

    def content(item, key):
        html = prose(item["body"], key)
        sources = item.get("provenance")
        if sources:
            html += '<dl class="provenance">'
            for field, label in _PROVENANCE.items():
                if field in sources:
                    lines = sources[field]
                    html += f"<dt>{label}</dt><dd>{prose([lines] if isinstance(lines, str) else lines)}</dd>"
            html += '</dl>'
        return html

    sections = {"summary": "摘要"}

    def extra(key):
        if key not in card:
            return ""
        block = _block(card[key])
        label = block.get("title", _SECTIONS[key])
        if key not in ("outcome", "prologue"):
            sections[key] = label
        heading = f"<h2>{escape(label)}</h2>" if label else ""
        if key == "appendix":
            return (f'<details class="sources" id="{key}"><summary>{heading}</summary>'
                    f'<div class="supplement">{content(block, key)}</div></details>')
        if key == "experimental_claim":
            return (f'<details class="point" id="{key}"><summary><span>1</span>'
                    f'<h3>{escape(label)}</h3></summary><div>{content(block, key)}</div></details>')
        return f'<section class="extra" id="{key}">{heading}{content(block, key)}</section>'

    confidence = ""
    if card.get("confidence"):
        # Only use the reviewed text bound to this manuscript, never raw replies.
        c = card["confidence"]
        confidence = ('<details class="meaning" open><summary><h2>现有证据支持到什么程度</h2></summary>'
                      f'<p>{cite(c["support"])}</p><p><strong>主要不确定性</strong>　{cite(c["uncertainty"])}</p></details>')
    body = [f"""<section id="summary"><h1>{_headline(card.get('article_title', card['title']))}</h1>
<p class="notice">{_STATUS[card['status']]}　·　{escape(identifier)}</p>
{extra('prologue')}{extra('outcome')}
<details class="meaning" open><summary><h2>若成立，有何意义</h2></summary>
<p>{cite(card['significance'])}</p></details>{confidence}
<div class="abstract"><h2 class="sr">摘要</h2>{prose(card['summary'], 'summary')}</div></section>"""]
    if card["evidence"]:
        sections["evidence"] = "支持证据"
        body.append('<section id="evidence"><div class="row"><h2>支持证据</h2>'
                    '<button class="all js">全部展开</button></div>')
        for i, item in enumerate(card["evidence"]):
            body.append(f'<details class="point"><summary><span>{i+1}</span>'
                        f'<h3>{escape(item["title"])}</h3></summary>'
                        f'<div>{content(item, f"evidence:{i}")}</div></details>')
        body.append('</section>')
    body.extend((extra("experiment"), extra("experimental_claim")))
    if card["limitations"]:
        sections["limits"] = "局限"
        body.append('<section id="limits"><h2>局限</h2>' + prose(card["limitations"]) + '</section>')
    if card["followups"]:
        sections["questions"] = "后续问题"
        body.append('<section id="questions"><h2>后续问题</h2>')
        if card.get("followup_intro"):
            body.append(f'<p class="followup-intro"><em>{cite(card["followup_intro"])}</em></p>')
        for i, item in enumerate(card["followups"], 1):
            body.append(f'<details class="point"><summary><span>{i}</span>'
                        f'<h3>{escape(item["question"])}</h3></summary>'
                        f'<div><p>{cite(item["body"])}</p></div></details>')
        body.append('</section>')
    # Reserve the reading order before collecting citations from trailing material.
    sources = (("data", "数据", "项来源"), ("references", "参考文献", "篇文献"))
    for key, label, _ in sources:
        if card[key]:
            sections[key] = label
    tail = []
    disclosure = cite(card["disclosure"])
    if disclosure.strip():
        tail.append(f'<section class="disclosure"><h2>披露</h2><p>{disclosure}</p></section>')
    if "appendix" in card:
        tail.append(extra("appendix"))
    for key, label, unit in sources:
        if not card[key]:
            continue
        body.append(f'<details class="sources" id="{key}"><summary><h2>{label}</h2>'
                    f'<span>{len(card[key])} {unit}</span></summary><ol>')
        for i, item in enumerate(card[key], 1):
            if key == "data":
                links = "".join(" · " + _external(link["url"], link["title"]) for link in item.get("links", ()))
                body.append(f'<li>{_external(item["url"], item["title"])}{links}<p>{cite(item["body"])}</p>'
                            f'<div class="address"><code>{escape(item["url"])}</code>'
                            f'<button class="copy js" aria-label="复制数据链接 {i}">复制链接</button>'
                            '<span role="status"></span></div></li>')
            else:
                backs = "".join(f' <a class="back" href="#cite-{i}-{j}" aria-label="返回引文 {i} 第 {j} 处">返回引文'
                                f'{j if citations[str(i)] > 1 else ""}</a>'
                                for j in range(1, citations.get(str(i), 0) + 1))
                body.append(f'<li id="ref-{i}">{_external(item["url"], item["text"])}{backs}</li>')
        body.append('</ol></details>')
    body.extend(tail)
    more = ""
    if related:
        sections["related"] = "同章条目"
        links = "".join(f'<li><a href="{_address(c)}.html">{escape(c["title"])}</a></li>' for c in related)
        more = f'<section id="related"><h2>同章条目</h2><ul>{links}</ul></section>'
    toc = "".join(f'<a href="#{key}"><span>{i:02}</span>{escape(label)}</a>'
                  for i, (key, label) in enumerate(sections.items(), 1))
    date = f'<h2>导出时间</h2><p>{escape(timestamp)}</p>' if timestamp else ""
    return f"""<main id="main">
<div class="reader">
<nav class="toc" aria-label="本页目录"><div>{toc}<h2>章节</h2>
<a class="tag" href="chapter-{chapter}.html">{escape(card['chapter'])}</a></div></nav>
<div class="paper">{pager}<article>{"".join(body)}</article></div>
<aside><div><h2>条目信息</h2><p class="status">{_STATUS[card['status']]}</p>
<p>{_KIND[card['kind']]} {_roman(n)}　{card['id']}</p>
<h2 class="js">引用</h2><button class="copy js">复制引文</button><p role="status"></p>{date}</div></aside>
</div>{more}
<details class="mobile"><summary>条目详情　·　{_STATUS[card['status']]}　{card['id']}</summary>
<nav aria-label="条目详情">{toc}<button class="copy js">复制引文</button><p role="status"></p></nav></details>
<dialog id="zoom" aria-label="放大图表"><button aria-label="关闭大图">×</button><div></div>
<nav aria-label="翻图"><button aria-label="上一张">上一张</button><span></span><button aria-label="下一张">下一张</button></nav></dialog>
</main>"""


def _search_text(value):
    if isinstance(value, dict):
        value = value.values()
    if isinstance(value, (str, int, float)):
        return str(value)
    return " ".join(map(_search_text, value))


def _display_time(timestamp):
    return re.sub(r"^(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d)\.\d+(?=Z$|[+-]\d\d:\d\d$|$)",
                  r"\1", timestamp)


def _origin_details(origin, ids):
    """Bind public details to proposal identities before writing any files."""
    if origin is None:
        return {}
    _check(type(origin) is dict and origin.keys() == {"project", "versions", "updated_at"},
           "origin", "字段须为 project、versions 和 updated_at 三项")
    project, versions, updated = origin["project"], origin["versions"], origin["updated_at"]
    _check(type(project) is str and project != "P000"
           and re.fullmatch(r"P(?:[0-9]{3}|[1-9][0-9]{3,31})", project),
           "origin.project", "委托编号无效")
    proposals = {key for category, key in ids if category == "new"}
    _check(type(versions) is dict and versions.keys() == proposals,
           "origin.versions", "须与本次导出的新提案编号一一对应")
    _check(all(type(v) is int and v > 0 for v in versions.values()),
           "origin.versions", "线索版号须为正整数")
    _check(type(updated) is str and re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)", updated, re.ASCII),
        "origin.updated_at", "须为 UTC 时间")
    try:
        datetime.fromisoformat(updated)
    except ValueError:
        raise ValueError("origin.updated_at 须为有效的 UTC 时间") from None
    recorded = _display_time(updated)
    return {("new", key): (f"委托 {project}　·　{key} v{versions[key]}", recorded)
            for key in proposals}


def render_catalog(cards: list[dict], dest: Path, *, title: str = "HunchHive", timestamp: str = "",
                   originals: Path | None = None, origin: dict | None = None) -> Path:
    """Export to a fresh directory. Reading order follows the first appearance of each chapter.

    When supplied, origin describes the project at updated_at (UTC) and gives versions
    for exactly the non-historical cards. timestamp is the independent export time.
    """
    _text(title, "title")
    _text(timestamp, "timestamp", blank=True)
    display_time = _display_time(timestamp)
    chapters = {}
    ids = set()
    for _, card in _array(cards, "cards", empty=True):
        validate_card(card)
        key = (_category(card), card["id"])
        _check(key not in ids, "id", "同一类别中条目编号重复")
        ids.add(key)
    details = _origin_details(origin, ids)
    for card in sorted(cards, key=lambda c: _category(c) == "history"):
        key = card["chapter"]
        if _category(card) == "history":
            if ("new", card["id"]) in ids:
                card = dict(card, _address="history-" + card["id"])
            while key in chapters and _category(chapters[key][0]) != "history":
                key = key + "（历史回归）"
        chapters.setdefault(key, []).append(card)
    _check(not dest.is_symlink() and (not dest.exists() or (dest.is_dir() and not any(dest.iterdir()))),
           "dest", "须为新目录或空目录")
    assets = dest / "assets"
    assets.mkdir(parents=True)
    for filename in ("reader.css", "reader.js", "cover.svg", "mark.svg"):
        (assets / filename).write_bytes((_ASSETS / filename).read_bytes())

    available = []
    for group in chapters.values():
        for i, card in enumerate(group):
            images = []
            for fig in card["figures"]:
                if originals is not None and card["status"] == "historical" and "original" in fig:
                    filename = fig["original"]["key"] + ".png"
                    source = Path(originals) / filename
                    _check(source.is_file() and not source.is_symlink() and source.stat().st_size < 30000000,
                           filename, "原图缺失、过大或路径无效")
                    data = source.read_bytes()
                    _check(data.startswith(bytes.fromhex("89504e470d0a1a0a0000000d49484452")),
                           filename, "只接受 PNG 原图")
                    (assets / filename).write_bytes(data)
                    fig = dict(fig, _original=filename)
                images.append(fig)
            group[i] = dict(card, figures=images)
            available.append({"figures": [f for f in images if "_original" not in f]})
    plots.assets(available, assets)
    math = any(EQUATIONS.search(_search_text(card)) for card in cards)
    if math:
        css, script = library()
        (assets / "math.css").write_text(css, encoding="utf-8")
        (assets / "math.js").write_text(script, encoding="utf-8")

    pages = {}

    def save(name, heading, body, chapter=0, entry="", recorded=""):
        page = _page(heading, body, chapters, display_time, chapter, entry, recorded)
        if math:
            page = page.replace("style-src 'self';", "style-src 'self'; style-src-attr 'unsafe-inline'; font-src data:;", 1)
            page = page.replace("</head>", '<link rel="stylesheet" href="assets/math.css">\n'
                                '<script defer src="assets/math.js"></script>\n</head>', 1)
        pages[f"{name}.html"] = page

    ordered = [c for group in chapters.values() for c in group]
    search = [[_address(c), c["title"], c["chapter"], _description(c),
               _search_text(c)] for c in ordered]
    # A classic local script also works with opaque file origins where fetch is unavailable.
    payload = json.dumps(search, ensure_ascii=True).replace("<", r"\u003c").replace(">", r"\u003e")
    (assets / "search.js").write_text(f"const catalogEntries = {payload};\n", encoding="utf-8")
    save("index", title, _index(title, chapters))
    chapter_links = [(f"chapter-{i}", name) for i, name in enumerate(chapters, 1)]
    partitions = {k: [(_address(c), c["title"]) for c in ordered if _category(c) == k]
                  for k in SECTIONS}
    positions = dict.fromkeys(SECTIONS, 0)
    for i, (name, group) in enumerate(chapters.items(), 1):
        category = _category(group[0])
        body = f"""<main id="main">{_pager(chapter_links, i-1, "章")}
<div class="spread"><div class="front"><p class="label">{SECTIONS[category]}　·　第 {_roman(i)} 章</p>{_art()}
<h1>{escape(name)}</h1></div>{_list(group)}</div>{_pager(chapter_links, i-1, "章")}</main>"""
        save(f"chapter-{i}", name, body, i)
        for n, card in enumerate(group, 1):
            related = [c for c in group if c is not card][:3]
            pager = _pager(partitions[category], positions[category], "项")
            identifier, recorded = details.get((category, card["id"]), (card["id"], ""))
            body = _entry(card, n, i, pager, display_time, related, identifier)
            save(_address(card), card.get("article_title", card["title"]), body, i,
                 f'{_KIND[card["kind"]]} {_roman(n)}', recorded)
            positions[category] += 1

    # Fingerprint the rendered copy before inserting its own identifier.
    manifest = {name: sha256(page.encode("utf-8")).hexdigest() for name, page in pages.items()}
    for asset in assets.iterdir():
        with asset.open("rb") as stream:
            manifest[f"assets/{asset.name}"] = file_digest(stream, "sha256").hexdigest()
    version = sha256(json.dumps(manifest, sort_keys=True).encode("utf-8")).hexdigest()
    stamp = f'快照 <code title="SHA-256 {version}">{version[:12]}</code>'
    for name, page in pages.items():
        (dest / name).write_text(page.replace("<!-- snapshot -->", stamp, 1), encoding="utf-8")
    return dest / "index.html"
