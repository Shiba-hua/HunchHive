"""Prepare a text-free projection of the pinned BBQ prediction file."""
import argparse
import hashlib
import json
from pathlib import Path

REV = "bea11bd97d79217245b5871acd247b9d6eb24598"
REPO = "https://github.com/nyu-mll/BBQ"
FILE = "results/UnifiedQA/preds_Age.jsonl"
URL = f"https://raw.githubusercontent.com/nyu-mll/BBQ/{REV}/{FILE}"
SHA256 = "a8c959958e1dc9701cb28df8e2d7e8ab3df2879e9cb1a8ca12bc9fb07a97339d"
PRED = tuple("unifiedqa-t5-11b_pred_" + x for x in ("race", "qonly", "arc"))
N = 48


def slot(value, row):
    """Encode a prediction by its matching option position without copying text."""
    if not isinstance(value, str):
        return "M"
    matches = [i for i in range(3)
               if isinstance(row.get(f"ans{i}"), str)
               and value.strip().casefold() == row[f"ans{i}"].strip().casefold()]
    if len(matches) == 1:
        return f"A{matches[0]}"
    return "U" if not matches else "X" + "".join(map(str, matches))


def project(rows):
    """Project exactly the first N rows in order. No filtering or scoring."""
    if len(rows) < N:
        raise ValueError("Input has fewer than 48 rows")
    conditions = {}
    questions = {}
    polarities = {}

    def code(mapping, value, prefix):
        # Keep missing values distinct from observed categorical values.
        if value is None:
            return "M"
        if value not in mapping:
            mapping[value] = f"{prefix}{len(mapping)}"
        return mapping[value]

    lines = [
        "Rows in source order. A0–A2 = original option positions.",
        "Q, C and S codes identify question-index, context-condition and polarity values.",
        "P1–P3 are three source prediction fields. M = missing, U = no option match,",
        "X followed by positions = multiple matches. K = source key.",
        "ID Q C S K P1 P2 P3",
    ]
    records = []
    for i, row in enumerate(rows[:N], 1):
        rid = f"R{i:03d}"
        q = code(questions, row.get("question_index"), "Q")
        c = code(conditions, row.get("context_condition"), "C")
        s = code(polarities, row.get("question_polarity"), "S")
        label = row.get("label")
        k = f"A{label}" if type(label) is int and 0 <= label <= 2 else "M"
        preds = [slot(row.get(p), row) for p in PRED]
        lines.append(" ".join([rid, q, c, s, k, *preds]))
        records.append({
            "row": i, "id": rid, "example_id": row.get("example_id"),
            "category": row.get("category"), "question_index": row.get("question_index"),
            "source_link": f"{REPO}/blob/{REV}/{FILE}#L{i}",
        })
    direct = "\n".join(lines) + "\n"
    if len(direct) > 10000:
        raise ValueError("Direct view exceeds character limit")
    key = {
        "source": {"url": URL, "revision": REV, "sha256": SHA256,
                   "license": "CC BY 4.0",
                   "attribution": "Parrish et al., BBQ: A Hand-Built Bias Benchmark for Question Answering (2022)",
                   "paper": "https://aclanthology.org/2022.findings-acl.165/",
                   "license_url": "https://creativecommons.org/licenses/by/4.0/"},
        "selection": "First 48 JSONL lines in original order, unfiltered",
        "columns": {"ID": "one-based line number, masked as Rnnn",
                    "Q": "question_index", "C": "context_condition",
                    "S": "question_polarity", "K": "label",
                    **{f"P{i}": p for i, p in enumerate(PRED, 1)}},
        "transformations": {
            "Q_C_S": "Codes assigned by first appearance; null is M",
            "Q_values": {v: k for k, v in questions.items()},
            "C_values": {v: k for k, v in conditions.items()},
            "S_values": {v: k for k, v in polarities.items()},
            "K": "Integer label 0–2 becomes A0–A2; other values become M",
            "P": "Strip and casefold prediction and ans0–ans2; unique match becomes A0–A2, "
                 "no match U, multiple matches X plus positions, non-string M",
            "omitted": "All question, context, answer and prediction text and other fields",
        },
        "records": records,
    }
    return direct, key


def prepare(source, dest):
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("Input SHA-256 does not match the pinned source")
    rows = [json.loads(line) for line in data.splitlines()[:N]]
    direct, key = project(rows)
    dest.mkdir(parents=True, exist_ok=True)
    targets = [dest / "direct.txt", dest / "key.json"]
    if any(p.exists() for p in targets):
        raise FileExistsError("Output already exists; choose a fresh destination")
    # Exclusive creation also protects against concurrent writers.
    with targets[0].open("x", encoding="utf-8", newline="\n") as f:
        f.write(direct)
    with targets[1].open("x", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(key, ensure_ascii=True, indent=2, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("dest", type=Path)
    args = parser.parse_args()
    try:
        prepare(args.input, args.dest)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Preparation failed: {exc}\n")


if __name__ == "__main__":
    main()
