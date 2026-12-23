"""Exercise literal numeric tokens at the operator boundary, without launching jobs."""
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from hunchhive import resources
from hunchhive.engine import Hive, projects
from hunchhive.store import dumps, load_record


ROOT = Path(__file__).resolve().parents[1]
BASE = 10**18


class LiteralResources(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.home = self.root / "ledger"

    def cli(self, *args, text=None, error=False):
        response = subprocess.run(
            [sys.executable, "-B", "-m", "hunchhive", "--home", self.home, *args],
            input=text, capture_output=True, text=True, cwd=ROOT, timeout=15,
        )
        self.assertEqual(response.returncode, 2 if error else 0, response.stderr or response.stdout)
        return json.loads(response.stderr if error else response.stdout, parse_float=Decimal)

    def assess(self, caps, need, **kwargs):
        spec = '{"limits":{' + caps + '},"options":[{"sufficient":true,' + need + '}]}'
        return self.cli("assess", "-", text=spec, **kwargs)

    def test_spelling_cannot_change_a_hard_limit(self):
        for key in ("hours", "gpu_hours"):
            other = ('"hours":1000000000000000256,"gpus":1,' if key == "gpu_hours"
                     else '"gpu_hours":0,"gpus":0,')
            prefix = other + '"assets":[],"' + key + '":'
            for cap, equal, excess in (
                (str(BASE), "1.0e18", str(BASE + 1) + ".0"),
                ("1e18", str(BASE) + ".0", str(BASE + 1)),
                (str(BASE) + ".0", str(BASE), "1.000000000000000001e18"),
                ("1E+18", "10000000000000000000e-1", str(BASE) + ".1"),
                (str(BASE) + ".1", "10000000000000000001e-1", "1.0000000000000000002e18"),
                ("0.3", "3e-1", "0.30000000000000004"),
                ("0", "0.0", "1e-400"),
            ):
                with self.subTest(key=key, cap=cap, excess=excess):
                    self.assertEqual(self.assess(prefix+cap, prefix+equal)["status"], "feasible")
                    self.assertEqual(self.assess(prefix+cap, prefix+excess)["status"], "infeasible")

    def test_capacity_and_asset_paths(self):
        caps = '"hours":0.1,"gpus":3.0,"gpu_hours":1,"assets":["a/b"]'
        option = '"hours":1e-1,"gpus":3e0,"assets":["a/b"],"gpu_hours":'
        self.assertEqual(self.assess(caps, option+"0.3")["status"], "feasible")
        self.assertIn("乘积", self.assess(caps, option+"0.30000000000000001", error=True)["error"])
        self.assertEqual(self.assess(caps, '"gpu_hours":0.30000000000000001')["status"], "infeasible")
        self.assertEqual(self.assess(caps, '"gpu_hours":0.3')["status"], "unknown")
        self.assertIn("缺少资产", self.assess(caps, option.replace("a/b", "a/c")+"0.3")["reasons"][0])
        for key in ("hours", "gpus"):
            self.assertEqual(self.assess(f'"{key}":0e0', '"gpu_hours":1e-400')["status"], "infeasible")
        self.assertEqual(self.assess('"gpus":1e18', '"gpus":1000000000000000001.0')["status"], "infeasible")
        for bad in ('"gpus":1.00000000000000001', '"hours":-1e-400', '"hours":"1.0"',
                    '"hours":true', '"hours":NaN', '"hours":1e999999999', '"hours":1,"hours":2'):
            with self.subTest(bad=bad):
                self.assertIn("error", self.assess(bad, option+"0.3", error=True))

    def project(self, max_hours, minutes="1.0000000000000000001e21"):
        self.cli("init")
        spec = self.root / "input.json"
        spec.write_text('{"question":"fixture","budget":{"max_workers":1.0,"max_calls":2e0,'
                        '"max_gpus":1e0,"max_gpu_hours":' + max_hours + ',"max_minutes":' + minutes +
                        '},"validation":{"hours":1.0000000000000000001e18,'
                        '"gpu_hours":0,"gpus":0,"assets":["a/b"]}}', encoding="utf-8")
        self.pid = self.cli("new", spec)["id"]
        raw = self.root / "fixture.txt"
        raw.write_text("inert", encoding="utf-8")
        meta = dict(name="fixture", uri="urn:fixture:input", kind="record", access="public",
                    version="1", license="test", status="active", verification="fixture")
        self.sid = self.cli("source", self.pid, "-", raw, text=json.dumps(meta))["id"]

    def test_proposal_revision_and_reopened_exports(self):
        self.project("0.300000000000000000000001")
        for row in (self.cli("show", self.pid), self.cli("list")[0]):
            self.assertEqual(row["validation"]["hours"], Decimal("1000000000000000000.1"))
            self.assertEqual(row["budget"]["max_gpu_hours"], Decimal("0.300000000000000000000001"))
            self.assertEqual(row["budget"]["max_minutes"], 10**21+100)
        spec = ('{"title":"fixture","claim":"claim","test":"test","rationale":"fixture",'
                '"evidence":[{"text":"fixture","source":"' + self.sid + '","locator":"line"}],'
                '"options":[{"gpus":0,"assets":["a/b"],"gpu_hours":0,'
                '"sufficient":true,"hours":1000000000000000000.1}]}')
        lead = self.cli("propose", self.pid, "-", text=spec)
        self.assertEqual(lead["resources"]["status"], "feasible")
        revision = self.cli("revise", self.pid, lead["id"], "1", "-", "fixture",
                            text=spec.replace("1000000000000000000.1", "10000000000000000002e-1"))
        self.assertEqual(revision["resources"]["status"], "infeasible")
        current = self.cli("show", self.pid, lead["id"], "--history")
        self.assertEqual(current["options"][0]["hours"], Decimal("1000000000000000000.2"))
        self.assertEqual(current["history"][0]["options"][0]["hours"], Decimal("1000000000000000000.1"))
        out = self.root / "notes"
        self.cli("export", self.pid, out, "--mode", "notes")
        record = json.loads((out / "record.json").read_text(encoding="utf-8"), parse_float=Decimal)
        self.assertEqual(record["leads"][lead["id"]]["options"], current["options"])
        self.cli("export", self.pid, self.root / "board", "--mode", "workbench")
        self.assertEqual(self.cli("verify")["integrity"], "ok")

    def reserve(self, minutes, *, error=False):
        return self.cli("reserve", self.pid, "-", error=error,
                        text='{"purpose":"fixture","permission":"fixture","sources":["' + self.sid +
                             '"],"gpus":1.0,"minutes":' + minutes + '}')

    def test_reserve_release_and_resume(self):
        self.project("1.0000000000000000001e18")
        self.assertIn("卡时", self.reserve("60000000000000000006.1", error=True)["error"])
        job = self.reserve("6.0000000000000000006e19")
        self.assertEqual(job["reserved_hours"], Decimal("1000000000000000000.1"))
        self.assertIn("卡数", self.reserve("1e-400", error=True)["error"])
        result = self.cli("release", self.pid, job["id"], "10000000000000000002e-1", "receipt")
        self.assertTrue(result["overrun"])
        self.assertEqual(result["actual"], Decimal("1000000000000000000.2"))
        store = Hive(self.home)
        with store.transaction(False) as db:
            states = projects(db)
        for p in [states[0], store.get(self.pid)]:
            self.assertEqual(resources.charged(p), Fraction(5*BASE+1, 5))
            self.assertEqual(p["gpu_hours"], result["actual"])
            self.assertEqual(p["allocations"][0]["minutes"], 60*BASE+6)
        self.assertIn("超支", self.cli("resume", self.pid, error=True)["error"])
        self.assertEqual(self.cli("verify")["integrity"], "ok")

    def test_exact_cumulative_charges_and_wall_limit(self):
        self.project("0.3", "1.0000000000000000001e18")
        self.assertIn("剩余时间", self.reserve("1000000000000000000.2", error=True)["error"])
        first = self.reserve("6.0")
        self.cli("release", self.pid, first["id"], ".1", "receipt")
        self.assertIn("卡时", self.reserve("12.000000000000000000000001", error=True)["error"])
        second = self.reserve("12e0")
        self.cli("release", self.pid, second["id"], "2e-1", "receipt")
        self.assertEqual(resources.charged(Hive(self.home).get(self.pid)), Fraction(3, 10))
        self.assertIn("卡时", self.reserve("1e-400", error=True)["error"])

    def test_literal_is_not_a_rounded_recurring_display(self):
        self.project("1")
        job = self.reserve("4")
        reply = self.cli("release", self.pid, job["id"], "0.06666666666666667", "receipt")
        self.assertTrue(reply["overrun"])
        self.assertEqual(resources.charged(Hive(self.home).get(self.pid)), Fraction("0.06666666666666667"))

    def test_budget_extremes_and_integrity(self):
        self.cli("init")
        spec = ('{"question":"fixture","budget":{"max_workers":128.0,"max_calls":1,'
                '"max_gpus":0,"max_gpu_hours":0,"max_minutes":1e4301},'
                '"validation":{"hours":0.30000000000000000001}}')
        for invalid in (spec.replace("128.0", "128.00000000000000000001"),
                        spec.replace('"max_gpu_hours":0', '"max_gpu_hours":1e-400')):
            self.assertIn("error", self.cli("new", "-", text=invalid, error=True))
        pid = self.cli("new", "-", text=spec)["id"]
        self.assertEqual(self.cli("show", pid)["budget"]["max_minutes"], 10**4301)
        self.cli("export", pid, self.root / "board", "--mode", "workbench")
        self.assertEqual(self.cli("verify")["events"], 1)
        with Hive(self.home).transaction() as db:
            db.execute("UPDATE projects SET data=replace(data,?,?)",
                       ("0.30000000000000000001", "0.30000000000000000002"))
        self.assertIn("不一致", self.cli("verify", error=True)["error"])

    def test_legacy_json_and_python_callers(self):
        data = {"budget": {"max_minutes": 1.0, "max_gpu_hours": 1e-7},
                "validation": {"hours": -0.0, "gpu_hours": 1e18, "assets": ['"hours":42', "数据"]},
                "allocations": [{"gpus": 1, "minutes": 1.0, "actual": 0.1}], "gpu_hours": 0.0,
                "measurements": [{"value": 0.125}], "probability": 0.5}
        raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        decoded = load_record(raw)
        self.assertEqual(dumps(decoded), raw)
        self.assertIs(type(decoded["probability"]), float)
        caps = dict(gpus=1, hours=0.3, gpu_hours=0.3, assets=[])
        need = dict(caps, sufficient=True, gpu_hours=0.1+0.2)
        with self.assertRaisesRegex(ValueError, "乘积"):
            resources.assess(caps, [need])
        cap = dict(caps, hours=1)
        self.assertEqual(resources.assess(cap, [dict(need, hours=1)])["status"], "infeasible")
        need["gpu_hours"] = Decimal("0.1")+Decimal("0.2")
        self.assertEqual(resources.assess(caps, [need])["status"], "feasible")
