"""Ledger-based separation of human calibration examples from blind reviews."""
from __future__ import annotations

import json
import re

from . import roles
from .store import digest, require, schema, sha, string

_WORKFLOW_KINDS = frozenset(roles.RULES) | {
    "analysis", "answer", "appraisal", "external", "feedback", "grade",
    "grading", "prompt", "receipt", "response", "review", "tool-output",
}
_TEXT_FIELDS = ("body", "next", "rationale", "reason", "summary", "text")
_JSON_START = re.compile(r'[\[{]')
_MAX_JSON_FAILURES = 10000


def validate_reference(reference):
    """Validate the immutable case identifier and version declared by the operator."""
    schema(reference, "lead version")
    lid = string(reference["lead"], "校准参考条目编号", 180)
    require(lid == reference["lead"], "校准参考条目编号不能带首尾空白")
    version = reference["version"]
    require(type(version) is int and version > 0, "校准参考条目版本须为正整数")


def _lead_family(p, lead):
    # Current merges are explicit identity links. An undone merge no longer joins the leads.
    family = {lead["id"]}
    while True:
        linked = set(family)
        for lid, other in p["leads"].items():
            main = other.get("merged_into")
            if main and (main in family or lid in family):
                linked.update((lid, main))
        if linked == family:
            return family
        family = linked


def _versions(lead):
    return (lead, *lead.get("history", ()))


def _lineage(index, src):
    try:
        return {src["id"], *index.related(src, papers=True, upstream=True)}
    except KeyError:
        raise ValueError("校准材料或线索材料的上游来源未登记") from None


def _load(store, key):
    try:
        return store.load(key)
    except (OSError, ValueError):
        raise ValueError("无法核验校准所需的材料或工作记录快照") from None


def _fold(value):
    return " ".join(value.split())


def _known_artifacts(store, projects, pid, target_leads, exclude_task):
    """Index records, substantive text fields and immutable workflow blobs."""
    hashes, texts = set(), set()

    def add_text(value):
        if isinstance(value, str) and value.strip():
            texts.add(_fold(value))

    def add_record(record):
        hashes.add(digest(record))
        for key in _TEXT_FIELDS:
            add_text(record.get(key))

    for project in projects:
        local = project["id"] == pid
        for tid, task in project["tasks"].items():
            if local and tid == exclude_task:
                continue
            hashes.update(task[key] for key in ("prompt", "receipt") if task.get(key))
            answer = task.get("answer")
            if answer:
                add_record(answer)
                for row in answer.get("observations", ()):
                    add_record(row)
                for row in answer.get("measurements", ()):
                    hashes.add(digest(row))
            elif task.get("receipt") and (task.get("lead") in target_leads or
                                          task.get("role") in roles.REVIEW | {"external"}):
                # Failed settlement can retain a response without a task answer.
                try:
                    receipt = json.loads(_load(store, task["receipt"]))
                except (ValueError, RecursionError):
                    raise ValueError("无法核验已有答复回执") from None
                require(isinstance(receipt, dict), "已有答复回执格式无效")
                answer = receipt.get("result")
                if isinstance(answer, dict):
                    add_record(answer)
                else:
                    add_text(answer)
                    add_text(receipt.get("text"))

        for note in project["messages"]:
            if not (local and exclude_task is not None and note.get("author") == exclude_task):
                add_record(note)
        for lid, other in project["leads"].items():
            target = local and lid in target_leads
            for version in _versions(other):
                for key in ("reviews", "grades", "external", "appraisals", "decisions"):
                    if key in {"appraisals", "decisions"} and not target:
                        continue
                    for record in version.get(key, ()):
                        if local and exclude_task is not None and record.get("task") == exclude_task:
                            continue
                        add_record(record)
                        if "answer" in record:
                            add_record(record["answer"])
                        if record.get("disposition"):
                            add_record(record["disposition"])
                if target:
                    for key in ("title", "claim"):
                        add_text(version.get(key))
                    for row in version.get("evidence", ()):
                        add_record(row)
                    for row in version.get("measurements", ()):
                        hashes.add(digest(row))
    return hashes, texts


def _json_values(text):
    """Find complete JSON values within plaintext, fences, and JSONL."""
    decoder = json.JSONDecoder()
    pos = len(text) - len(text.lstrip())
    if text[pos:pos + 1] == '"':
        try:
            obj, pos = decoder.raw_decode(text, pos)
        except ValueError:
            pass
        else:
            yield obj

    failures = 0
    while match := _JSON_START.search(text, pos):
        try:
            obj, pos = decoder.raw_decode(text, match.start())
        except ValueError:
            failures += 1
            require(failures < _MAX_JSON_FAILURES, "校准材料包含过多无法核验的 JSON 片段")
            pos = match.end()
        except RecursionError:
            raise ValueError("校准材料的 JSON 嵌套过深") from None
        else:
            yield obj


def _matches(data, hashes, texts):
    if sha(data.strip()) in hashes:
        return True
    # Decode spans of UTF-8 text even if raw snapshots contain some binary bytes.
    # A BOM can also identify a UTF-16 or UTF-32 document.
    if data.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        encoding = "utf-32"
    elif data.startswith((b"\xfe\xff", b"\xff\xfe")):
        encoding = "utf-16"
    else:
        encoding = "utf-8-sig"
    text = data.decode(encoding, errors="replace")
    if _fold(text) in texts or any(_fold(line) in texts for line in text.splitlines()):
        return True
    pending = list(_json_values(text))
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            if _fold(value) in texts or sha(value.strip().encode(errors="replace")) in hashes:
                return True
            pending.extend(_json_values(value))
        elif isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, dict):
            try:
                if digest(value) in hashes:
                    return True
            except (ValueError, UnicodeError, RecursionError):
                # Non-canonical outer objects can still wrap a valid record.
                pass
            pending.extend(value.values())
    return False


def validate(store, index, p, lead, src, *, exclude_task=None):
    """Check fresh ledger evidence. Return None or raise ValueError; never write."""
    if src is None:
        return
    require(isinstance(src, dict) and src.get("kind") == "human-calibration" and
            src.get("masked") is True and src.get("raw") != src.get("view"),
            "使用单独登记并匿名化的人工校准样例")
    reference = src.get("reference")
    require(reference is not None, "人工校准样例须登记 reference 条目及版本")
    sid, pid = src.get("id"), p["id"]
    require(isinstance(sid, str) and index.owner.get(sid) == pid and index.items.get(sid) == src,
            "人工校准样例须属于本委托且与当前登记一致")
    index.verify_inputs(pid, [sid], send=True)

    require(isinstance(lead, dict) and isinstance(lead.get("id"), str), "人工校准需要指定待评线索")
    lid = lead["id"]
    current = next((project for project in index.projects if project["id"] == pid), None)
    latest = current["leads"].get(lid) if current else None
    require(latest and latest["version"] == lead.get("version"), "待评线索版本已改变")
    family = _lead_family(current, latest) | _lead_family(p, lead)
    target_ids = {key.casefold() for key in family}

    if exclude_task is not None:
        require(isinstance(exclude_task, str), "重验需要有效盲评任务编号")
        task = current["tasks"].get(exclude_task) or p["tasks"].get(exclude_task)
        require(task and task.get("role") == "mock-grader" and task.get("lead") == lid and
                task.get("version") == lead["version"] and task.get("job", {}).get("calibration") == sid,
                "只能排除正在重验的校准盲评自身")

    def check_reference(metadata):
        validate_reference(metadata)
        ref = metadata["lead"].casefold()
        require(ref not in target_ids and ref.removeprefix(pid.casefold() + "/") not in target_ids,
                "人工校准样例不能引用待评线索或其合并条目的任何版本")

    check_reference(reference)
    lineage = _lineage(index, src)
    target_sources = set()
    for state in (current, p):
        for key in family:
            if key in state["leads"]:
                for version in _versions(state["leads"][key]):
                    target_sources.update(version.get("sources", ()))
    for key in target_sources:
        item = index.items.get(key)
        require(item is not None, "待评线索的材料未登记，无法核验校准样例")
        require(lineage.isdisjoint(_lineage(index, item)), "校准样例与待评线索使用了同源材料")

    # A packet built from an older project copy must still see newer indexed
    # evidence. Conversely, a caller's transaction may have unsaved additions.
    projects = index.projects if p == current else (*index.projects, p)
    hashes, texts = _known_artifacts(store, projects, pid, family, exclude_task)
    inspected = set()
    for key in sorted(lineage):
        item = index.items[key]
        require(item["kind"].strip().casefold() not in _WORKFLOW_KINDS,
                "校准样例的别名或上游登记为工作记录、评分或答复")
        if key != sid and "reference" in item:
            check_reference(item["reference"])
        for blob in {item["raw"], item["view"]} - inspected:
            data = _load(store, blob)
            require(blob not in hashes and not _matches(data, hashes, texts),
                    "校准样例的原件、匿名视图或上游含已有工作记录、人工评价、评分或答复")
            inspected.add(blob)
