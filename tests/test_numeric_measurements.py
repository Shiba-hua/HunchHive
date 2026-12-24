"""Raw JSON tokens through the CLI, a local stdout fixture and the ledger."""
from decimal import Decimal, localcontext
from fractions import Fraction
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from hunchhive import evidence, precision, presentation, roles, runtime
from hunchhive.engine import Hive
from hunchhive.store import dumps, load_record


ROOT = Path(__file__).resolve().parents[1]
BASE = "1000000000000000000"
NEXT = "1000000000000000001"
# Expected, observed, absolute tolerance, outcome. Keep literal tokens until decoding.
CASES = (
    (BASE, NEXT, "0", "conflict"),
    (BASE, NEXT + ".0", "0", "conflict"),
    (BASE, "1.000000000000000001e18", "0", "conflict"),
    (BASE + ".1", "10000000000000000001e-1", "0.0", "match"),
    (BASE + ".1", BASE + ".2", "1e-1", "match"),
    (BASE + ".1", BASE + ".2", "0.099999999999999999999999999999", "conflict"),
    ("-" + BASE + ".1", "-1.0000000000000000002E+18", "0.1", "match"),
    ("-1e-400", "0", "0", "conflict"),
    ("-1e-400", "1e-400", "2e-400", "match"),
    ("-1e-80", "1", "1", "conflict"),
    ("1e-80", "1", "0." + "9"*80, "match"),
    ("1e-80", "1", "0.9999999999999999999999999999999", "conflict"),
    ("-1e10000", "1e-10000", "1e10000", "conflict"),
)


def row(i, value, denominator="null", tolerance=None):
    fields = (f'"metric":"m{i}","scope":"sample","unit":"ns",'
              f'"value":{value},"denominator":{denominator}')
    if tolerance is not None:
        fields += f',"evidence":{i},"tolerance":{tolerance},"precision":"clock resolution"'
    return "{" + fields + "}"


def events(text):
    return (
        dict(type="thread.started", thread_id="test-thread"),
        dict(type="turn.started"),
        dict(type="item.completed", item=dict(type="agent_message", id="final", text=text)),
        dict(type="turn.completed", usage=dict(input_tokens=1, output_tokens=2)),
    )


def turn(text):
    result = runtime._Turn()
    for event in events(text):
        result.feed(json.dumps(event).encode())
    result.require_completed()
    return result.result


class NumericMeasurements(unittest.TestCase):
    def test_cli_stdout_receipt_reopen_and_export(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        home = root / "ledger"
        store = Hive(home, create=True)
        pid = store.new("fixture", dict(max_calls=2, max_minutes=5, max_workers=1), {})["id"]
        source = dict(name="sample", uri="urn:sample", version="1", license="test", kind="record",
                      access="public", status="active", verification="fixture")
        sid = store.source(pid, source, b"synthetic clock readings")["id"]
        plan, readings, observations = [], [], []
        for i, (expected, observed, tolerance, _) in enumerate(CASES):
            observations.append(dict(source=sid, locator=str(i), text=f"time {expected} ns"))
            plan.append(row(i, expected, NEXT + ".0", tolerance))
            readings.append(row(i, observed, "1.000000000000000001e18"))
        spec = ('{"title":"time","claim":"claim","test":"test","options":[],'
                '"evidence":' + json.dumps(observations) + ',"measurements":[' + ",".join(plan) + ']}')
        reply = ('{"summary":"measured","verdict":"support","measurements":[' +
                 ",".join(readings) + ']}')

        # The only executable on the child PATH is this fixture. Exercise the
        # real login check, stdout framing, final-message parsing and dispatch.
        fake = root / "codex"
        wire = "\n".join(map(json.dumps, events(reply)))
        fake.write_text(f"#!{sys.executable}\nimport sys\n"
                        "if sys.argv[1:] == ['login', 'status']:\n"
                        "    print('Logged in using ChatGPT')\n"
                        "else:\n    sys.stdin.read()\n"
                        f"    print({wire!r})\n", encoding="utf-8")
        fake.chmod(0o700)

        def cli(*args, text=None, code=0):
            p = subprocess.run([sys.executable, "-B", "-m", "hunchhive", "--home", home, *args],
                               env=dict(os.environ, PATH=str(root), CODEX_HOME=str(root)),
                               cwd=ROOT, input=text, capture_output=True, text=True, timeout=15)
            self.assertEqual(p.returncode, code, p.stderr or p.stdout)
            return json.loads(p.stderr if code else p.stdout, parse_float=Decimal)

        invalid = spec.replace('"tolerance":0,', '"tolerance":-1e-400,', 1)
        self.assertIn("容差", cli("propose", pid, "-", text=invalid, code=2)["error"])
        lid = cli("propose", pid, "-", text=spec)["id"]
        job = dict(model="fixture", role="re-measurer", sources=[sid], lead=lid, version=1, focus="time")
        task = cli("run", pid, "-", "--backend", "cli", "--execute", text=json.dumps(job))
        self.assertEqual(task["status"], "complete")
        reopened = Hive(home)
        project = reopened.get(pid)
        raw = reopened.load(project["tasks"][task["id"]]["receipt"])
        receipt = json.loads(raw, parse_float=Decimal)
        self.assertEqual(dumps(load_record(raw)).encode(), raw)
        expected_reply = json.loads(reply, parse_float=Decimal)
        self.assertEqual(receipt["result"], expected_reply)
        self.assertEqual(task["answer"], expected_reply)
        shown = cli("show", pid, lid)
        self.assertTrue(any("复测冲突" in issue for issue in shown["issues"]))
        notes = root / "notes"
        cli("export", pid, notes, "--mode", "notes")
        record = json.loads((notes / "record.json").read_text(encoding="utf-8"), parse_float=Decimal)
        for lead in (project["leads"][lid], shown, record["leads"][lid]):
            review = lead["reviews"][0]
            self.assertEqual(review["answer"], expected_reply)
            for i, (x, y, t, outcome) in enumerate(CASES):
                with self.subTest(i=i):
                    m, c = lead["measurements"][i], review["comparison"][i]
                    self.assertEqual((m["value"], m["tolerance"]), (Decimal(x), Decimal(t)))
                    self.assertEqual((c["expected"], c["observed"], c["tolerance"], c["status"]),
                                     (Decimal(x), Decimal(y), Decimal(t), outcome))
                    self.assertEqual((c["denominator"], c["observed_denominator"]), (int(NEXT), int(NEXT)))
        board = presentation.snapshot(reopened)
        json.dumps(board, allow_nan=False)
        self.assertIn(NEXT, board["projects"][0]["leads"][0]["reviews"][0]["summary"])
        cli("revise", pid, lid, "1", "-", "repeat", text=spec)
        previous = cli("show", pid, lid, "--history")["history"][0]
        self.assertEqual(previous["reviews"], shown["reviews"])
        self.assertEqual(cli("verify")["integrity"], "ok")

    def test_context_independent_arithmetic_and_counts(self):
        with localcontext() as ctx:
            ctx.prec = 2
            for x, y, t, status in CASES:
                with self.subTest(expected=x, observed=y):
                    lead = precision.loads('{"measurements":[' + row(0, x, "2e0", t) + ']}')
                    lead["evidence"] = [dict(source="s", text=x)]
                    evidence.validate_plan(lead)
                    answer = turn('{"measurements":[' + row(0, y, "2.0") + ']}')
                    evidence.validate_reading(answer["measurements"])
                    self.assertEqual(evidence.compare(lead, answer, ["s"])[0]["status"], status)
                    answer["measurements"][0]["denominator"] = 3
                    self.assertEqual(evidence.compare(lead, answer, ["s"])[0]["status"], "incomparable")

    def test_unsupported_tokens_fail_safely(self):
        for token in ("NaN", "Infinity", "-Infinity", "1e10001", "-1e-10001", "1e" + "9"*50,
                      "9"*4301, "0." + "0"*21000, '1,"value":2'):
            with self.subTest(token=token[:20]):
                with self.assertRaises(runtime._Stop) as error:
                    turn('{"measurements":[' + row(0, token) + ']}')
                self.assertEqual(error.exception.reason, "invalid_final_json")
        for den in ("true", "0", "-1", "1.0000000000000000001", "1e-400", "1e4300"):
            with self.subTest(den=den), self.assertRaises(ValueError):
                data = precision.loads('{"measurements":[' + row(0, "1", den) + ']}')
                evidence.validate_reading(data["measurements"])
        with self.assertRaises(ValueError):
            precision.loads('{"measurements":[' + ",".join(['{"denominator":1e600}']*3500) + ']}')
        m = json.loads(row(0, "1"))
        for value in (True, None, "1", float("inf"), float("nan"), Decimal("sNaN"),
                      Decimal("-1e10001"), Fraction(1, 3), 10**4300):
            with self.assertRaises(ValueError):
                evidence.validate_reading([dict(m, value=value)])
            with self.assertRaises(ValueError):
                evidence.compare(dict(evidence=[dict(source="s")],
                                      measurements=[dict(m, evidence=0, tolerance=value)]),
                                 dict(measurements=[m]), ["s"])
        for text in ("1e100000000000000000000000", "1e10001", "1.000000000000000000001", "-1"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                evidence.validate_plan(dict(evidence=[dict(text=text)],
                                            measurements=[dict(m, evidence=0, tolerance=0)]))

    def test_counts_and_signed_evidence(self):
        m = precision.loads(row(0, "-0.01", BASE + ".0", "0"))
        lead = dict(evidence=[dict(source="s", text="Time −1e−2.")], measurements=[m])
        evidence.validate_plan(lead)
        answer = turn('{"measurements":[' + row(0, "-1E-2", NEXT + ".0") + ']}')
        self.assertEqual(evidence.compare(lead, answer, ["s"])[0]["status"], "incomparable")
        del m["precision"]
        m["tolerance"] = Decimal("1e-400")
        with self.assertRaisesRegex(ValueError, "依据"):
            evidence.validate_plan(lead)

    def test_generic_numbers_and_legacy_spelling(self):
        grade = turn('{"summary":"ok","verdict":"support","scientific":3,"technical":4,"probability":0.6}')
        roles.validate("mock-grader", grade)
        self.assertIs(type(grade["probability"]), float)
        self.assertIs(type(precision.loads('{"value":0.1}')["value"]), float)
        raw = '{"comparison":[{"expected":1e-07,"observed":-0.0,"tolerance":0.1}],"measurements":[{"value":1.0}]}'
        self.assertEqual(dumps(load_record(raw)), raw)
