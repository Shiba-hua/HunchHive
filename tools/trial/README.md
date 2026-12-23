# Prepare a blinded projection

This utility projects the first 48 original lines of the BBQ UnifiedQA Age
predictions in order. It performs no model runs, scoring, or analysis.

Run from the repository root with a local copy of the pinned input.

```sh
python3 tools/trial/prepare.py INPUT DEST
```

Use a fresh, ignored local destination. The input hash must match the pinned
SHA-256. The command writes `direct.txt` and `key.json`. Keep both outputs
and the source outside version control. The key contains source identifiers,
links and decoding information and should be kept separate from the direct
view during a blinded reading. No original question, context, or answer text
is emitted.

The direct view uses sequential record IDs, option positions A0–A2, and
first-seen codes for question index, context condition and question polarity. M denotes a missing
or non-string prediction, U denotes an unmatched prediction, and X followed
by positions denotes multiple matches. Prediction matching strips surrounding
whitespace and ignores case. The key records the field mapping and all
transformations. The source key is the original integer label.

Source is [BBQ, Parrish et al. (2022)](https://aclanthology.org/2022.findings-acl.165/),
[official repository](https://github.com/nyu-mll/BBQ), at revision
`bea11bd97d79217245b5871acd247b9d6eb24598`.
[Original prediction file](https://raw.githubusercontent.com/nyu-mll/BBQ/bea11bd97d79217245b5871acd247b9d6eb24598/results/UnifiedQA/preds_Age.jsonl)
has SHA-256 `a8c959958e1dc9701cb28df8e2d7e8ab3df2879e9cb1a8ca12bc9fb07a97339d`.
The dataset is distributed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
This projection changes the representation and omits text fields.
