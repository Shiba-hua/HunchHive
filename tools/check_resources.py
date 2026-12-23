#!/usr/bin/env python3
"""Replay the frozen resource cases through the standalone HunchHive CLI."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs" / "validation" / "resources-data"
SUITES = ("oracle-1.json", "oracle-2.json", "oracle-3.json",
          "oracle-b1.json", "oracle-manual.json")
STATUSES = ("feasible", "infeasible", "unknown")


def case_key(case):
    """Compare resource inputs, ignoring display names and list ordering."""
    def fields(value, keys):
        result = {key: value.get(key) for key in keys}
        if result.get("assets") is not None:
            result["assets"] = sorted(set(result["assets"]))
        return result

    keys = ("gpus", "gpu_hours", "hours", "assets")
    options = case["options"]
    if options is not None:
        options = sorted(json.dumps(fields(option, (*keys, "sufficient")), sort_keys=True)
                         for option in options)
    return json.dumps([fields(case["limits"], keys), options], sort_keys=True)


def assess_case(case):
    spec = {key: case[key] for key in ("limits", "options")}
    result = subprocess.run(
        [str(ROOT / "hh"), "assess", "-"],
        cwd=ROOT,
        input=json.dumps(spec),
        encoding="utf-8",
        capture_output=True,
        check=True,
        timeout=30,
    )
    reply = json.loads(result.stdout)
    if not isinstance(reply, dict) or reply.get("status") not in STATUSES:
        raise ValueError("invalid status in CLI response")
    reasons = reply.get("reasons")
    if not isinstance(reasons, list) or not reasons or any(
        not isinstance(reason, str) or not reason.strip() for reason in reasons
    ):
        raise ValueError("CLI response must contain nonempty reasons")
    return reply["status"]


def verify_suite(name, cases):
    expected = Counter()
    observed = Counter()
    matched = 0
    for case in cases:
        want = case["expected"]
        expected[want] += 1
        try:
            got = assess_case(case)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            observed["error"] += 1
            print(f"{name} {case['id']}: expected {want}; {exc}", file=sys.stderr)
            if isinstance(exc, subprocess.CalledProcessError) and exc.stderr.strip():
                print(exc.stderr.strip(), file=sys.stderr)
            continue
        observed[got] += 1
        if got == want:
            matched += 1
        else:
            print(f"{name} {case['id']}: expected {want}, got {got}", file=sys.stderr)

    counts = ", ".join(f"{key} {observed[key]}/{expected[key]}" for key in STATUSES)
    print(f"{name}: {matched}/{len(cases)} matched; observed/expected {counts}; "
          f"CLI or response errors {observed['error']}")
    return matched


def main():
    try:
        checksums = {}
        for line in (DATA / "SHA256SUMS").read_text(encoding="ascii").splitlines():
            digest, name = line.split()
            checksums[name] = digest
        suites = {}
        for name in SUITES:
            raw = (DATA / name).read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != checksums.get(name):
                raise ValueError(f"SHA-256 mismatch: {name}")
            suites[name] = json.loads(raw)
            print(f"{name}: SHA-256 {digest}", flush=True)
    except (OSError, ValueError) as exc:
        print(f"Could not verify fixture inputs: {exc}", file=sys.stderr)
        return 1

    seen = {}
    for name, cases in suites.items():
        for case in cases:
            key = case_key(case)
            label = f"{name}:{case['id']}"
            if key in seen:
                print(f"Duplicate input: {label} = {seen[key]}")
            else:
                seen[key] = label

    matched = sum(verify_suite(name, cases) for name, cases in suites.items())
    total = sum(len(cases) for cases in suites.values())
    print(f"Total: {matched}/{total} matched")
    return 0 if matched == total else 1


if __name__ == "__main__":
    sys.exit(main())
