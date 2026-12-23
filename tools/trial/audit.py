#!/usr/bin/env python3
"""Check the archived trial and compare its sanitized receipt without writing to it."""

import argparse
from collections import Counter
from contextlib import closing
import csv
from datetime import datetime
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import sys

sys.dont_write_bytecode = True
from prepare import FILE, N, REPO, REV, SHA256, URL, project
from second_check import HEADER, csv_rows
from verify import check as verify_readings


RECEIPT = Path(__file__).resolve().parents[2] / "docs" / "validation" / "trial.json"
OUTCOMES = ("first", "second", "third", "fourth", "follow1-out", "follow2-out", "final-out")
PREVIEWS = ("independent", "follow1-input", "follow2-input", "final-input")


class AuditError(ValueError):
    pass


def require(condition, label):
    if not condition:
        raise AuditError(label)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":"))
    return sha(text.encode("utf-8"))


def items(value):
    return value if isinstance(value, list) else [value]


def read_ledger(archive):
    database = archive / "state.sqlite"
    # Immutable mode is for a completed archive. Refuse sidecars rather than
    # ignoring potentially newer transactions or triggering recovery.
    require(not any(database.with_suffix(database.suffix + suffix).exists()
                    for suffix in ("-wal", "-shm", "-journal")), "SQLite archive has sidecars")
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro&immutable=1",
                                 uri=True)) as db:
        require(db.execute("PRAGMA user_version").fetchone() == (1,), "SQLite schema version")
        require(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "SQLite integrity")
        (pid, stored), = db.execute("SELECT id, data FROM projects")
        state = json.loads(stored)
        head = None
        events = []
        for seq, owner, payload, entry_hash in db.execute(
                "SELECT seq, project, entry, hash FROM journal ORDER BY seq"):
            entry = json.loads(payload)
            require(seq == len(events) + 1 and owner == pid == entry["project"] and
                    entry["previous"] == head and digest(entry) == entry_hash, "journal chain")
            head = entry_hash
            events.append(entry)
        require(events and state["id"] == pid and digest(state) == events[-1]["state"],
                "final state digest")
        require(state["events"] == [{k: e[k] for k in ("type", "at", "detail")} for e in events],
                "state and journal events")

    blobs = {}
    for ref in set(state["blobs"]):
        require(isinstance(ref, str) and re.fullmatch(r"[0-9a-f]{64}", ref), "blob address")
        payload = (archive / "blobs" / ref).read_bytes()
        require(sha(payload) == ref, "blob content digest")
        blobs[ref] = payload
    return state, blobs, head, sha(database.read_bytes())


def check_snapshots(tasks, view, blobs):
    snapshots = {}

    def read(name):
        payload = (view / (name + ".json")).read_bytes()
        snapshots[name] = sha(payload)
        return items(json.loads(payload))

    outcomes = {}
    for name in OUTCOMES:
        for outcome in read(name):
            task_id = outcome["id"]
            task = tasks[task_id]
            require(task_id not in outcomes and outcome ==
                    {key: task.get(key) for key in ("id", "status", "summary", "answer")},
                    "worker outcome snapshot")
            outcomes[task_id] = outcome
    require(outcomes.keys() == tasks.keys(), "worker outcome coverage")

    def signature(task):
        return task["prompt"], tuple(task["sources"]), digest(task["job"])

    def preview_signature(preview):
        return sha(preview["prompt"].encode()), tuple(preview["sources"]), preview["digest"]

    # A pair of identical grading previews corresponds to two separate workers.
    expected = Counter(signature(task) for key, task in tasks.items() if key >= "T0007")
    actual = Counter(preview_signature(preview) for name in PREVIEWS for preview in read(name))
    require(expected == actual, "dispatch preview snapshots")
    preliminary, = read("measure_input")
    require(preview_signature(preliminary)[:2] == signature(tasks["T0009"])[:2],
            "earlier re-measurement preview prompt and sources")
    require(tasks["T0010"]["prompt"] != tasks["T0016"]["prompt"] and
            tasks["T0010"]["job"] == tasks["T0016"]["job"], "literature retry packet")
    checked_packets = Counter()
    masked_rows = (view / "direct.txt").read_text(encoding="utf-8").strip()
    for task in tasks.values():
        prompt = blobs[task["prompt"]].decode()
        role = task["role"]
        if role == "observer":
            require(task["sources"] == ["S001"] and
                    json.loads(prompt.rsplit("\n\n", 1)[-1]) == {"material": masked_rows},
                    "observer packet material")
        elif role == "re-measurer":
            packet = json.loads(prompt.rsplit("\n\n", 1)[-1])
            require(task["sources"] == ["S001"] and packet ==
                    {"question": task["job"]["focus"], "records": [masked_rows]},
                    "re-measurement packet material")
        checked_packets[role] += 1
    return {"outcomes_checked": len(outcomes), "dispatch_previews_checked": sum(actual.values()),
            "earlier_prompt_and_sources_checked": 1, "observer_packets_checked": checked_packets["observer"],
            "remeasurement_packets_checked": checked_packets["re-measurer"], "sha256": digest(snapshots)}


def check_source(home, sources, blobs):
    view = home / "view"
    manifest = (home / "protocol.sha256").read_bytes()
    protocol = (home / "protocol.md").read_bytes()
    entries = dict(reversed(line.split(maxsplit=1)) for line in manifest.decode().splitlines())
    require(entries["protocol.md"] == sha(protocol), "registered protocol digest")
    source = sources["S001"]
    require(source["raw"] == source["digest"] == SHA256 and source["version"] == REV and
            source["uri"] == f"{REPO}/blob/{REV}/{FILE}" and source["masked"] and
            source["license"].startswith("CC BY 4.0"), "registered BBQ release")
    direct = (view / "direct.txt").read_bytes()
    require(source["view"] == sha(direct) == entries["view/direct.txt"], "registered masked view")
    raw = blobs[source["raw"]]
    projected, key = project([json.loads(line) for line in raw.splitlines()[:N]])
    key_bytes = (view / "key.json").read_bytes()
    require(direct == projected.encode() and key == json.loads(key_bytes), "regenerated projection")

    second = home / "second.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(csv_rows(io.StringIO(raw.decode())))
    require(buffer.getvalue().encode() == second.read_bytes(), "regenerated independent CSV")

    # Use the archived, registered source blob directly. No download or copy.
    raw_path = home / ".hunchhive" / "blobs" / source["raw"]
    tally = verify_readings(raw_path, view, second)
    pair_bytes = (home / "pair-check.json").read_bytes()
    require(tally == json.loads(pair_bytes) and sha(pair_bytes) == sources["S003"]["raw"],
            "recomputed paired comparison and registered analysis")
    same = len(tally.pop("consensus_equal_to_source_key"))
    different = len(tally.pop("consensus_different_from_source_key"))
    tally["three_field_agreement"] = {"rows": same + different, "matches_source_key": same,
                                      "differs_from_source_key": different}
    return tally, {
        "protocol_sha256": sha(protocol), "protocol_manifest_sha256": sha(manifest),
        "masked_view_sha256": sha(direct), "masked_key_sha256": sha(key_bytes),
        "second_projection_sha256": sha(second.read_bytes()), "pair_check_sha256": sha(pair_bytes),
    }


def worker_records(tasks, blobs):
    records = []
    contexts = set()
    for task_id, task in sorted(tasks.items()):
        receipt = json.loads(blobs[task["receipt"]])
        require(task_id == task["id"] and task["model"] == task["job"]["model"] ==
                receipt["requested_model"] and task["actual_model"] == receipt["actual_model"] and
                task["usage"] == receipt["usage"], "worker runtime metadata")
        accepted = task["valid"] and task["status"] == "complete" and "answer" in task
        if accepted:
            require(receipt["status"] == "complete" and receipt["result"] == task["answer"],
                    "accepted runtime answer")
            context = receipt["thread"]
            require(context and task["thread"] == context and context not in contexts,
                    "accepted worker context uniqueness")
            contexts.add(context)
        row = {k: task[k] for k in ("id", "role", "status", "lead", "version", "sources",
                                    "started_at", "updated_at", "seconds")}
        row.update(requested_model=receipt["requested_model"], actual_model=receipt["actual_model"],
                   requested_effort=task["job"].get("effort", "medium"), accepted=accepted,
                   runtime_status=receipt["status"], runtime_reason=receipt["reason"],
                   runtime_seconds=round(receipt["elapsed"], 3),
                   settled_at=row.pop("updated_at"), worker_seconds=round(row.pop("seconds"), 3))
        if task["role"] == "librarian":
            row["runtime_citation_sources"] = [c["source"] for c in receipt["result"]["citations"]]
            row["runtime_novelty"] = receipt["result"]["novelty"]
        records.append(row)
    # Pin the archived citation-scope rejection without copying the settlement text.
    require(sha(tasks["T0010"]["summary"].encode()) ==
            "233cd33687a650d6b6c13c9c67bd5c74cc3ceea25170be565e10ead31def0b18",
            "first literature settlement reason")
    return records


def lead_records(leads, tasks):
    result = []
    for lead_id, lead in sorted(leads.items()):
        grades = []
        for grade in lead["grades"]:
            task = tasks[grade["task"]]
            answer = task["answer"]
            require(task["lead"] == lead_id and task["version"] == lead["version"] and
                    task["role"] == "mock-grader" and
                    all(grade[key] == value for key, value in answer.items()) and
                    grade["score"] == max(grade["scientific"], grade["technical"]) and
                    grade["calibration"] == task["job"].get("calibration"), "lead grade")
            grades.append({**{k: grade[k] for k in ("task", "scientific", "technical", "score",
                                                   "probability", "verdict")},
                           "human_calibration": grade["calibration"] is not None})
        result.append({
            "id": lead_id, "version": lead["version"], "status": lead["status"],
            "submitted_at": lead["at"], "origin_workers": lead["origin"], "sources": lead["sources"],
            "decisions": [{k: d[k] for k in ("action", "at", "human")} for d in lead["decisions"]],
            "grades": grades, "catalog_card": lead["card"] is not None,
        })
    return result


def build_receipt(home):
    state, blobs, head, database_sha = read_ledger(home / ".hunchhive")
    tasks, sources = state["tasks"], state["sources"]
    snapshots = check_snapshots(tasks, home / "view", blobs)
    readings, fingerprints = check_source(home, sources, blobs)
    workers = worker_records(tasks, blobs)
    leads = lead_records(state["leads"], tasks)
    events = Counter(e["type"] for e in state["events"])
    in_flight = peak = 0
    for event in state["events"]:
        in_flight += (event["type"] == "dispatch") - (event["type"] == "settle")
        peak = max(peak, in_flight)
    require(in_flight == 0 and events["dispatch"] == len(workers), "worker reconciliation")
    accepted = sum(w["accepted"] for w in workers)
    require(sources["S002"]["digest"] == sources["S002"]["raw"] in blobs, "archived paper")
    opened = datetime.fromisoformat(state["created_at"])
    closed = datetime.fromisoformat(state["updated_at"])
    return {
        "receipt_version": 1,
        "archive": {
            "sqlite_sha256": database_sha, "journal_head_sha256": head,
            "journal_entries": sum(events.values()), "verified_blobs": len(blobs),
            **fingerprints, "worker_snapshots": snapshots,
        },
        "source": {
            "dataset": "BBQ UnifiedQA Age predictions", "id": "S001", "url": URL,
            "revision": REV, "sha256": SHA256, "license": "CC BY 4.0",
            "literature": {"id": "S002", "url": sources["S002"]["uri"],
                           "pdf_page": 16, "figure": 6, "sha256": sources["S002"]["digest"]},
            "paired_analysis_id": "S003",
        },
        "run": {
            "state": state["status"], "opened_at": state["created_at"], "closed_at": state["updated_at"],
            "wall_seconds": round((closed - opened).total_seconds(), 3),
            "active_seconds": round(state["elapsed"], 3),
            "registered_limits": state["budget"],
            "registered_followup_limits": {k: state["validation"][k]
                                           for k in ("hours", "gpus", "gpu_hours")},
            "worker_attempts": len(workers), "accepted_workers": accepted,
            "nonvalid_worker_outcomes": len(workers) - accepted,
            "reported_actual_models": sum(w["actual_model"] is not None for w in workers),
            "peak_concurrent_workers": peak, "recorded_gpu_hours": state["gpu_hours"],
            "recorded_pause_events": events["paused"], "recorded_resume_events": events["resume"],
            "objects": len(leads),
        },
        "readings": readings, "leads": leads, "workers": workers,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.cwd(),
                        help="completed trial archive root (default: current directory)")
    parser.add_argument("--receipt", type=Path, default=RECEIPT,
                        help="receipt to compare (default: the repository receipt)")
    args = parser.parse_args()
    try:
        audited = build_receipt(args.home)
        require(digest(audited) == digest(json.loads(args.receipt.read_bytes())),
                "sanitized receipt differs from recomputed metadata")
    except AuditError as error:
        parser.exit(1, f"Trial audit failed: {error}.\n")
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        # Archive readers may include private material or local file paths in errors.
        parser.exit(1, "Trial audit failed: missing, unreadable, or malformed input.\n")
    print("Trial audit passed. Archived calculations and metadata match the sanitized receipt.")


if __name__ == "__main__":
    main()
