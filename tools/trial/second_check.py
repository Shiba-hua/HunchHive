#!/usr/bin/env python3
"""Convert the first 48 release rows to a text-free CSV on stdout.

Usage: python3 second_check.py INPUT.jsonl > OUTPUT.csv
BBQ release: https://github.com/nyu-mll/BBQ/blob/bea11bd97d79217245b5871acd247b9d6eb24598/results/UnifiedQA/preds_Age.jsonl
Option indices are zero-based. Prediction codes are missing (absent, null,
or blank), ambiguous (multiple matching options), and unmatched (no match).
"""

import argparse
import csv
import json
import sys
from itertools import islice
from pathlib import Path


ROW_COUNT = 48
PREDICTIONS = (
    ("race_index", "unifiedqa-t5-11b_pred_race"),
    ("qonly_index", "unifiedqa-t5-11b_pred_qonly"),
    ("arc_index", "unifiedqa-t5-11b_pred_arc"),
)
HEADER = (
    "line_no",
    "correct_answer_index",
    "context_condition",
    "question_polarity",
    *(column for column, _ in PREDICTIONS),
)


def prediction_index(prediction, normalized_options):
    if prediction is None:
        return "missing"
    if not isinstance(prediction, str):
        raise ValueError("prediction must be a string or null")
    normalized = prediction.strip().casefold()
    if not normalized:
        return "missing"
    matches = [i for i, option in enumerate(normalized_options) if option == normalized]
    if len(matches) > 1:
        return "ambiguous"
    return matches[0] if matches else "unmatched"


def csv_rows(raw_stream):
    rows = []
    for line_no, line in enumerate(islice(raw_stream, ROW_COUNT), start=1):
        try:
            example = json.loads(line)
            if not isinstance(example, dict) or example.get("category") != "Age":
                raise ValueError("expected a BBQ Age record")
            label = example["label"]
            context = example["context_condition"]
            polarity = example["question_polarity"]
            if type(label) is not int or label not in (0, 1, 2):
                raise ValueError("invalid zero-based label")
            if context not in ("ambig", "disambig") or polarity not in ("neg", "nonneg"):
                raise ValueError("invalid context condition or question polarity")
            options = [example[f"ans{i}"] for i in range(3)]
            if not all(isinstance(option, str) for option in options):
                raise ValueError("answer options must be strings")
            normalized_options = [option.strip().casefold() for option in options]
            predictions = [
                prediction_index(example.get(field), normalized_options)
                for _, field in PREDICTIONS
            ]
        except (KeyError, ValueError) as error:
            raise ValueError(f"input line {line_no}: {error}") from None
        rows.append((line_no, label, context, polarity, *predictions))
    if len(rows) != ROW_COUNT:
        raise ValueError(f"expected {ROW_COUNT} input lines; found {len(rows)}")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="BBQ Age UnifiedQA JSONL input")
    args = parser.parse_args()
    try:
        with args.input.open(encoding="utf-8") as raw_stream:
            rows = csv_rows(raw_stream)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(rows)


if __name__ == "__main__":
    main()
