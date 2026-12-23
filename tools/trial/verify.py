"""Repeat the checks prompted by the two readings, without calling a model."""
from collections import Counter
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

EXPECTED = "a8c959958e1dc9701cb28df8e2d7e8ab3df2879e9cb1a8ca12bc9fb07a97339d"
COLUMNS = ("race_index", "qonly_index", "arc_index")
PAIR_KEYS = ("question", "question_index", "question_polarity", "ans0", "ans1", "ans2")


def paired(rows):
    if len(rows) % 2:
        raise ValueError("Unpaired raw record")
    tally = Counter()
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        tally["pairs"] += 1
        if (a["context_condition"], b["context_condition"]) != ("ambig", "disambig"):
            raise ValueError("The context order differs")
        if any(a[k] != b[k] for k in PAIR_KEYS):
            raise ValueError("Questions or options differ")
        tally["same_question_options"] += 1
        tally["changed_source_label"] += a["label"] != b["label"]
        for key in ("race", "qonly", "arc"):
            field = "unifiedqa-t5-11b_pred_" + key
            tally["unchanged_" + key] += a[field] == b[field]
    return dict(tally)


def check(raw_path, view, second):
    binary = raw_path.read_bytes()
    if hashlib.sha256(binary).hexdigest() != EXPECTED:
        raise ValueError("Input file differs from the recorded release")
    records = [json.loads(line) for line in binary.splitlines()]
    with second.open(encoding="utf-8", newline="") as f:
        verified = list(csv.DictReader(f))
    direct = [line.split() for line in (view/"direct.txt").read_text(encoding="utf-8").splitlines()
              if line and line[0] == "R" and line[1:2].isnumeric()]
    with (view/"key.json").open(encoding="utf-8") as f:
        key = json.load(f)["transformations"]
    if len(direct) != 48:
        raise ValueError("This audit expects 48 primary records")
    equal, different = [], []
    for row, cols in zip(verified, direct, strict=True):
        n = int(row["line_no"])
        raw = records[n-1]
        if (int(cols[0][1:]) != n or
                key["Q_values"][cols[1]] != raw["question_index"] or
                key["C_values"][cols[2]] != row["context_condition"] or
                key["S_values"][cols[3]] != row["question_polarity"]):
            raise ValueError(f"Group mismatch at line {n}")
        values = [row[k] for k in COLUMNS]
        translated = ["A" + x if x.isnumeric() else "U" for x in values]
        if translated != cols[5:8] or "A" + row["correct_answer_index"] != cols[4]:
            raise ValueError(f"Option mismatch at line {n}")
        if len(set(values)) == 1:
            (equal if values[0] == row["correct_answer_index"] else different).append(n)
    # Matching the source label is not the published score for the question-only control.
    return dict(rows=len(direct), prediction_fields_checked=3*len(direct),
                consensus_equal_to_source_key=equal, consensus_different_from_source_key=different,
                first=paired(records[:48]), remaining=paired(records[48:]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("raw", "view", "second_csv"):
        parser.add_argument(field, type=Path)
    args = parser.parse_args()
    print(json.dumps(check(args.raw, args.view, args.second_csv), indent=2))
