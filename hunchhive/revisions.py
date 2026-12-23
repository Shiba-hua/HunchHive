"""Carry contrary evidence across revisions, separately from current affirmative reviews."""
from __future__ import annotations

import unicodedata
from . import evidence
from .precision import number
from .store import require, string


def _plain(value):
    text = unicodedata.normalize("NFKC", value).strip()
    return " ".join(text.split()).rstrip("。.,，;；!?！？")


def _basis(lead):
    # Changing an ID or the order of evidence does not change an observation.
    originals = lead.get("evidence_originals", {})
    return frozenset((originals.get(e["source"], e["source"]), _plain(e["text"]))
                     for e in lead.get("evidence", []))


def _same(old, new):
    if _plain(old["claim"]) != _plain(new["claim"]):
        return False
    if "evidence_originals" in old and "evidence_originals" in new:
        return _basis(old) == _basis(new)
    return {_plain(e["text"]) for e in old["evidence"]} == {_plain(e["text"]) for e in new["evidence"]}


def _unchanged_measurement(old, current, readings):
    """A new title, test, denominator spelling or relaxed tolerance cannot cure a discrepancy."""
    for c in readings:
        if c["status"] != "conflict":
            continue
        src = c["source"]
        original = old.get("evidence_originals", {}).get(src, src)
        for m in current.get("measurements", []):
            sid = current["evidence"][m["evidence"]]["source"]
            same_file = (src == sid or original == current.get("evidence_originals", {}).get(sid, sid))
            if (same_file and all(_plain(c[k]) == _plain(m[k]) for k in evidence.CORE)
                    and c["denominator"] == m["denominator"] and number(c["expected"]) == number(m["value"])):
                return True
    return False


def _concerns(version):
    for r in version.get("reviews", []):
        a, role = r["answer"], r["role"]
        flags = []
        if any(c["status"] == "conflict" for c in r.get("comparison", [])):
            flags.append("复测冲突")
        if a["verdict"] == "challenge":
            flags.append("反证")
        if role == "librarian" and a.get("novelty") == "known":
            flags.append("主张已知")
        if role in {"librarian", "peer-reviewer", "auditor", "safety-reader", "grave-digger"} and a["verdict"] == "uncertain":
            flags.append("待核查")
        if role == "auditor" and any(a.get("checks", {}).get(k) is not True for k in evidence.CHECKS):
            flags.append("审计未通过")
        if flags:
            yield dict(key=r["task"], role=role, issue="、".join(flags), summary=a["summary"],
                       comparison=[c for c in r.get("comparison", []) if c["status"] == "conflict"])


def dispositions(lead):
    return {a["review_id"]: a for v in [*lead.get("history", []), lead]
            for a in v.get("prior_adjudications", [])}


def _unsettled(old, decisions):
    yield from _concerns(old)
    for r in old.get("external", []):
        if r["status"] != "complete":
            continue
        resolved = decisions.get(r["review_id"], r)
        verdict = resolved.get("verdict") if resolved.get("disposition", {}).get("human") is True else None
        if verdict == "no-objection":
            continue
        pending = verdict != "challenge"
        yield dict(key=r["review_id"], role="external", pending=pending, summary=r.get("text", ""),
                   issue="外审未处置" if pending else "外审反证", disposition=resolved.get("disposition"))


def _audits(lead):
    return [r for r in lead.get("reviews", []) if r["role"] == "auditor"
            and r["version"] == lead["version"] and r.get("manuscript") == evidence.manuscript(lead)
            and r["answer"]["verdict"] == "support"]


def prior(lead):
    """Local provenance only. Never attach old free text, votes or identities to a blind task."""
    if not lead.get("history"):
        return []
    decisions, audits, rows = dispositions(lead), _audits(lead), []
    for old in lead["history"]:
        for item in _unsettled(old, decisions):
            key = item["key"]
            reply = lead.get("responses", {}).get(key)
            checks = {r["task"]: r["answer"].get("resolutions", {}).get(key) for r in audits}
            if item.get("pending"):
                status = "须由研究者处置原外审"
            elif _unchanged_measurement(old, lead, item.get("comparison", [])):
                status = "同一材料和口径的冲突读数仍被沿用"
            elif "主张已知" in item["issue"] and _plain(old["claim"]) == _plain(lead["claim"]):
                status = "已知主张未改变"
            elif _same(old, lead) and not (item["role"] == "auditor" and old.get("card") != lead.get("card")):
                status = "主张和观察未作实质修订"
            elif not reply:
                status = "须说明修改及依据"
            elif not checks or not all(v is True for v in checks.values()):
                status = "修订说明尚未逐项通过本版审计"
            else:
                status = "已复核"
            rows.append(dict(item, version=old["version"], claim=old["claim"], response=reply,
                             audit=checks, resolved=status == "已复核", status=status))
    return rows


def validate_responses(lead):
    responses = lead.get("responses", {})
    require(isinstance(responses, dict), "responses 须按旧意见编号逐项说明")
    eligible = {i["key"] for i in prior(lead) if not i.get("pending")}
    for k, v in responses.items():
        require(k in eligible, "回复须引用旧版遗留问题，未读的外审须先由研究者处置")
        string(v, "请说明原异议、修改内容与可复查依据")


def issues(lead):
    return [f"旧版 v{i['version']} · {i['key']} · {i['issue']} · {i['status']}"
            for i in prior(lead) if not i["resolved"]]


def human_restrictions(project, lead):
    """A human hold applies to that submission even when the original is a merged child."""
    return [f"同稿 {o['id']} 仍受研究者的搁置或否决约束，须由研究者在原件明确重开"
            for o in project["leads"].values()
            if o["id"] != lead["id"] and o.get("human_hold") and _same(o, lead)]


def duplicate_issues(project, lead):
    """A new number or merging the old number must not erase an identical disputed submission."""
    problems = human_restrictions(project, lead)
    for other in project["leads"].values():
        if other["id"] == lead["id"]:
            continue
        decisions = dispositions(other)
        for old in [*other.get("history", []), other]:
            if _same(old, lead):
                for r in _unsettled(old, decisions):
                    problems.append(f"同一主张和观察已有异议 {other['id']} v{old['version']} · "
                                    f"{r['key']} · {r['issue']}，请在原记录中处置")
    return problems
