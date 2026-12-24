"""Compare measurements after a blind reading and bind a proposed text to the evidence."""
from __future__ import annotations

from decimal import Decimal
import re

from .precision import decimal, measurement_number, number
from .store import digest, require, schema, string

NUMBERS = re.compile(
    r"(?<![0-9.])[+\-−]?(?:\d+(?:,\d{3})*(?:\.\d+)?|\.\d+)(?:[eE][+\-−]?\d+)?(?!\d|\.\d)"
)
CORE = ("metric", "scope", "unit")
CHECKS = ("title", "claim", "evidence", "falsifier", "measurements", "experiment")
KINDS = ("observation", "measurement", "derivation", "qualitative")


def _tokens(text):
    return NUMBERS.findall(re.sub(r"\[\d+\]", "", text))


def _typed(m):
    for key in CORE:
        string(m[key], key, 500)
    den = m["denominator"]
    require(den is None or type(den) is int and measurement_number(den) and den > 0,
            "分母须为正整数，确无分母用 null")
    require(measurement_number(m["value"]), "复算数值必须是有限实数")


def _tolerance(item):
    tol = item["tolerance"]
    require(measurement_number(tol) and tol >= 0, "绝对容差须为非负有限数")
    return tol


def validate_plan(spec):
    """Incomplete exploratory leads may be logged, but cannot reach nomination."""
    checks = spec.get("measurements", [])
    require(isinstance(checks, list), "measurements 须为数组")
    seen = set()
    for e in spec["evidence"]:
        require(e.get("kind", "observation") in KINDS, "观察类别无效")
    for item in checks:
        schema(item, "metric scope unit denominator value tolerance evidence", "precision")
        _typed(item)
        i = item["evidence"]
        require(type(i) is int and 0 <= i < len(spec["evidence"]), "待核对的证据序号无效")
        ident = tuple(item[k] for k in CORE)
        require(ident not in seen, "同名量须区分范围、单位或指标")
        seen.add(ident)
        if _tolerance(item):
            string(item.get("precision"), "非零容差的测量精度依据")
        tokens = _tokens(spec["evidence"][i]["text"])
        values = {decimal(t.replace(",", "").replace("−", "-")) for t in tokens}
        require(Decimal(str(item["value"])) in values,
                "预登记值必须出现在对应证据原句中，数字请用阿拉伯数字")
    if "falsifier" in spec:
        string(spec["falsifier"], "可推翻条件")


def blind_targets(lead, ids):
    """No author, title, claimed value, comparator, denominator or tolerance in the task."""
    return [{k: m[k] for k in CORE}
            for m in lead.get("measurements", [])
            if lead["evidence"][m["evidence"]]["source"] in ids]


def validate_reading(items):
    require(isinstance(items, list), "复测回执应为数组")
    readings = {}
    for row in items:
        schema(row, "metric scope unit denominator value")
        _typed(row)
        key = tuple(row[k] for k in CORE)
        require(key not in readings, "同一结果不能重复登记")
        readings[key] = row
    return readings


def compare(lead, answer, ids):
    """Return an explicit result for each applicable target. A verdict is not a value."""
    readings = validate_reading(answer.get("measurements", []))
    comparisons = []
    for i, m in enumerate(lead.get("measurements", [])):
        source = lead["evidence"][m["evidence"]]["source"]
        if source not in ids:
            continue
        _typed(m)
        tolerance = _tolerance(m)
        r = readings.get(tuple(m[k] for k in CORE))
        status = "incomparable"
        if r and r["denominator"] == m["denominator"]:
            # Even Decimal subtraction rounds to the active context. Convert
            # each operand separately before doing any arithmetic.
            delta = abs(number(r["value"]) - number(m["value"]))
            status = "match" if delta <= number(tolerance) else "conflict"
        comparisons.append(dict(index=i, status=status, expected=m["value"], observed=r["value"] if r else None,
                                unit=m["unit"], source=source, scope=m["scope"], metric=m["metric"],
                                denominator=m["denominator"], observed_denominator=r["denominator"] if r else None,
                                tolerance=m["tolerance"]))
    return comparisons


def quantitative(lead):
    """Detect reported quantities without requiring a particular scientific method."""
    indices = set()
    for i, e in enumerate(lead["evidence"]):
        kind = e.get("kind", "observation")
        if (kind == "measurement" or e["source"] == lead.get("direct") or
                (kind not in {"derivation", "qualitative"} and _tokens(e["text"]))):
            indices.add(i)
    return indices


def needs_check(lead):
    return bool(lead.get("requires_measurement") or lead.get("measurements") or
                lead.get("direct") or quantitative(lead))


def _text(lines):
    return "\n".join(lines)


def _numbers(lead):
    reasons = []
    plan = lead.get("measurements", [])
    required = quantitative(lead)
    if (needs_check(lead) and not plan) or required - {m["evidence"] for m in plan}:
        reasons.append("数值主张缺少对应证据上的预登记量、口径和容差")
    matches = set()
    for r in lead["reviews"]:
        if r["role"] != "re-measurer" or r.get("version") != lead["version"]:
            continue
        for item in compare(lead, r["answer"], r.get("sources", [])):
            if item["status"] == "conflict":
                reasons.append(f"复测冲突 {r['task']} · {item['metric']} · "
                               f"{item['expected']} 与 {item['observed']}")
            elif item["status"] == "match" and r["answer"]["verdict"] == "support":
                matches.add(item["index"])
    for i, m in enumerate(plan):
        if i not in matches:
            reasons.append("尚无同口径复测支持 · " + m["metric"])
    return reasons


def manuscript(lead):
    """Pin the exact material audited, separate from the mutable decision history."""
    pinned = {k: lead.get(k) for k in ("title", "claim", "evidence", "test", "falsifier", "measurements",
                                      "direct", "card", "sources", "version")}
    if lead.get("responses"):
        pinned["responses"] = lead["responses"]
    return digest(pinned)


def audit_fields(lead):
    return CHECKS + (("confidence",) if (lead.get("card") or {}).get("confidence") else ())


def editorial_issues(lead):
    """Production gate for new proposals. Historic reconstructions have a separate path."""
    issues = _numbers(lead)
    card = lead.get("card")
    if not card:
        return issues
    if card.get("article_title", card["title"]) != lead["title"] or card["title"] != lead["title"]:
        issues.append("正文标题与所审主张的标题不一致")
    if card["status"] != "candidate" or card["kind"] != lead["kind"]:
        issues.append("正文状态或类别与本版不一致")
    if lead["claim"] not in _text(card["summary"]):
        issues.append("摘要须包含已登记的主张原句")
    tests = _text(item["question"] + "\n" + item["body"] for item in card["followups"])
    if not lead.get("falsifier") or lead["falsifier"] not in tests or lead["test"] not in tests:
        issues.append("后续问题缺少已登记的检验及可推翻条件")
    if not card["evidence"] or not (card["data"] or card["references"]):
        issues.append("送审正文须有可追溯的证据段和出处")
    mapped = set()
    for n, section in enumerate(card["evidence"]):
        body = _text(section["body"])
        linked = [i for i, e in enumerate(lead["evidence"]) if e["text"] in body]
        if not linked:
            issues.append(f"正文第 {n+1} 项未对应已登记的观察原句")
        mapped.update(linked)
    for i, e in enumerate(lead["evidence"]):
        if i not in mapped:
            issues.append(f"登记的证据 {i+1} 未写入正文")
        if i not in lead.get("linked", []):
            issues.append(f"证据 {i+1} 缺少可核对的来源版本与位置")
    has_experiment = "experiment" in card or "experimental_claim" in card or "outcome" in card
    if has_experiment and not lead.get("direct"):
        issues.append("实验或进展栏目缺少直接证据")
    if lead.get("direct"):
        direct = [item for item in lead["evidence"] if item["source"] == lead["direct"]]
        if not direct:
            issues.append("直接实验须列入证据")
        for key in ("experiment", "experimental_claim", "outcome"):
            if key in card:
                value = card[key]
                if isinstance(value, dict):
                    value = value["body"]
                text = value if isinstance(value, str) else _text(value)
                if not any(e["text"] in text for e in direct):
                    issues.append("实验栏目与直接证据未对应 · " + key)
    # Resolve ambiguity in prose through a separate auditor reading this exact version.
    audit = [r for r in lead["reviews"] if r["role"] == "auditor" and r.get("version") == lead["version"]
             and r.get("manuscript") == manuscript(lead) and r["answer"].get("verdict") == "support"]
    if not audit:
        issues.append("缺少对本版完整正文、定量口径与依据的逐项独立审计")
    for r in audit:
        required = audit_fields(lead)
        pending = [k for k in required if r["answer"].get("checks", {}).get(k) is not True]
        if pending:
            issues.append(f"本版逐项审计仍有未通过项 {r['task']} · " + "、".join(pending))
    return issues


def linked_sources(lead, src):
    """A source link and the on-page locator must both be visible to the reader."""
    card = lead["card"]
    if not card:
        return []
    links = [*card["data"], *card["references"]]
    matched = []
    for i, e in enumerate(lead["evidence"]):
        source = src[e["source"]]
        for link in links:
            if link["url"].split("#")[0] != source["uri"].split("#")[0]:
                continue
            words = link.get("body", link.get("text", ""))
            if e["locator"] in words or ("#" in link["url"] and e["locator"] == link["url"].split("#", 1)[1]):
                matched.append(i)
                break
    return matched


def addresses(value):
    """Walk every structured source location, including data.links and figure credits."""
    if isinstance(value, dict):
        if "url" in value:
            yield value["url"]
        for child in value.values():
            yield from addresses(child)
    elif isinstance(value, list):
        for child in value:
            yield from addresses(child)


def require_sources(card, selected, sources):
    """Every destination must be covered by a specific active dependency before review."""
    active = {sources[sid]["uri"].split("#")[0] for sid in selected
              if sid in sources and sources[sid]["status"] == "active"}
    for link in addresses(card):
        require(link.split("#")[0] in active, "正文中的链接未登记为有效材料，含附加链接和原图出处")
