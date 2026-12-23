from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import tempfile
import unittest
from unittest.mock import patch

from hunchhive import controls, dispatch, external
from hunchhive.__main__ import execute, parser
from hunchhive.engine import Hive
from hunchhive.external import import_review, prepare, run


PACKET = {
    "claim": "分离变量后，效果仍然存在。",
    "evidence": 'Two repeats.\n"Keep these quotes." $(echo literal)',
    "limitations": "",
}
PROVIDERS = ("kimi-code", "zcode", "dsh")


class _Fixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.home = self.root / "home"
        self.home.mkdir()
        self.config_dir = self.home / ".config" / "hunchhive"
        self.config = self.config_dir / "external.json"
        self.bridge = self.config_dir / "bridges" / "review"
        self.enterContext(patch.object(external, "getpwuid"))
        external.getpwuid.return_value.pw_dir = str(self.home)
        self.hive = Hive(self.root / "ledger", create=True)
        self.pid = self.hive.new("Fixture", dict(max_workers=4, max_calls=30, max_minutes=15), {})["id"]
        self.source = self.hive.source(self.pid, dict(
            name="fixture", uri="https://example.invalid/fixture", kind="record",
            license="CC0", verification="test only", access="public", status="active", version="v1"),
            b"synthetic")["id"]
        self.spec = dict(title="Test", claim=PACKET["claim"], test="Compare", options=None,
                         evidence=[dict(source=self.source, locator="row", text=PACKET["evidence"])])
        self.lid = self.hive.propose(self.pid, self.spec)["id"]
        self.args = (self.hive, self.pid, self.lid, 1)

    def configure(self, provider="dsh"):
        self.bridge.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps({
            "version": 1,
            "providers": {provider: str(self.bridge)},
        }), encoding="utf-8")

    def write_bridge(self, body):
        self.bridge.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
        self.bridge.chmod(0o700)


class ExternalReviewTests(_Fixture):
    def approved_run(self, provider="dsh", **options):
        preview = controls.preview(*self.args, provider)
        result = controls.send(*self.args, provider, approval=preview["approval_digest"],
                               human=True, confirm_rights=True, **options)
        if result["pending"]:
            controls.confirm(self.hive, self.pid, result["id"], human=True, confirmed_stopped=True)
        return result

    def test_prepare_exports_only_the_three_fields_as_data(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                result = prepare(provider, PACKET)
                self.assertEqual(result["status"], "unavailable")
                self.assertEqual(result["provider"], provider)
                self.assertEqual(result["reason"], "manual_required")
                _, payload = result["text"].split("\n\n", 1)
                self.assertEqual(json.loads(payload), PACKET)
                self.assertNotIn("actual_model", result)

    def test_invalid_packets_do_not_echo_rejected_input(self):
        packets = (
            {**PACKET, "private_field": "unapproved material"},
            {"claim": "unapproved material"},
            {**PACKET, "limitations": ["unapproved material"]},
            "unapproved material",
        )
        for packet in packets:
            for result in (prepare("kimi", packet), run("kimi", packet, approved=True)):
                with self.subTest(input_type=type(packet)):
                    self.assertEqual(result, {
                        "status": "error",
                        "provider": "kimi-code",
                        "text": "",
                        "reason": "invalid_packet",
                    })

    def test_unknown_provider_is_an_error_without_echo(self):
        for result in (prepare("unknown", PACKET), run("unknown", PACKET),
                       import_review("unknown", "Review")):
            self.assertEqual(result, {
                "status": "error",
                "provider": None,
                "text": "",
                "reason": "unknown_provider",
            })

    def test_non_boolean_approval_does_not_authorize_execution(self):
        for approval in (False, None, "yes", 1):
            with self.subTest(approval=approval):
                result = run("dsh", PACKET, approved=approval)
                self.assertEqual(result["status"], "unavailable")
                self.assertEqual(result["reason"], "approval_required")
                self.assertEqual(result["text"], "")

    def test_invalid_timeouts_return_errors(self):
        for timeout in (0, -1, True, 0.5, "180"):
            with self.subTest(timeout=timeout):
                result = run("zcode", PACKET, approved=True, timeout=timeout)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["reason"], "invalid_timeout")

    @unittest.skipUnless(os.name == "posix", "requires executable POSIX test shims")
    def test_approval_never_launches_even_an_installed_cli(self):
        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            marker = Path(directory, "launched")
            binary_names = ("kimi", "kimi-code", "zcode", "dsh")
            for name in binary_names:
                binary = Path(directory, name)
                binary.write_text(
                    f"#!{sys.executable}\n"
                    "from pathlib import Path\n"
                    "Path(__file__).with_name('launched').touch()\n",
                    encoding="utf-8",
                )
                binary.chmod(0o700)
            with patch.dict(os.environ, {"PATH": directory}):
                for name in binary_names:
                    self.assertEqual(shutil.which(name), str(Path(directory, name)))
                for provider in PROVIDERS:
                    with self.subTest(provider=provider):
                        self.assertEqual(run(provider, PACKET, approved=True), {
                            "status": "unavailable",
                            "provider": provider,
                            "text": "",
                            "reason": "manual_required",
                        })
                        self.assertEqual(run(provider, PACKET)["reason"], "approval_required")
                        self.assertEqual(prepare(provider, PACKET)["reason"], "manual_required")
            self.assertFalse(marker.exists())

    def test_configured_bridge_receives_exact_preview_without_ambient_context(self):
        self.configure("kimi-code")
        self.write_bridge(
            "import json, os, sys\n"
            "assert len(sys.argv) == 1\n"
            "assert os.getcwd() == os.environ['HOME'] == os.environ['TMPDIR']\n"
            "assert os.listdir() == []\n"
            "assert os.environ['PATH'] == '/usr/bin:/bin'\n"
            "assert 'PROVIDER_API_KEY' not in os.environ and 'SSH_AUTH_SOCK' not in os.environ\n"
            "assert 'XDG_CONFIG_HOME' not in os.environ\n"
            "assert all(not os.isatty(fd) for fd in (0, 1, 2))\n"
            "wire = sys.stdin.buffer.read().decode('utf-8')\n"
            "print(json.dumps({'text': wire, 'actual_model': 'fixture-model'}))\n"
        )
        with patch.dict(os.environ, {
            "PROVIDER_API_KEY": "fake-credential",
            "SSH_AUTH_SOCK": "/unused-agent-socket",
            "HOME": str(self.root / "untrusted-home"),
            "XDG_CONFIG_HOME": str(self.root / "untrusted-config"),
            "TMPDIR": str(self.root / "untrusted-temp"),
            "PATH": str(self.root),
        }):
            preview = controls.preview(*self.args, " Kimi Code ")
            self.assertEqual(preview["reason"], "approval_required")
            self.assertEqual(preview["transport"]["provider"], "kimi-code")
            self.assertNotIn(str(self.root), json.dumps(preview))
            self.assertEqual(json.loads(preview["text"]), PACKET)
            self.assertEqual(prepare("dsh", PACKET)["reason"], "manual_required")
            result = controls.send(*self.args, "kimi", human=True, confirm_rights=True,
                                   approval=preview["approval_digest"])
        self.assertEqual(result, {
            "mode": "bridge", "review_id": "HH-001-v1-E001",
            "id": "T0001", "delivery": "stdin_written", "pending": False,
            "status": "complete",
            "provider": "kimi-code",
            "text": preview["text"],
            "actual_model": "fixture-model",
        })

    def test_consent_binds_packet_provider_path_and_executable(self):
        self.configure()
        self.write_bridge("print('{\"text\":\"fixture review\"}')\n")
        with patch.object(external, "_invoke_bridge") as invoke:
            preview = prepare("dsh", PACKET)
            digest = preview["approval_digest"]
            self.assertEqual(prepare("dsh", dict(reversed(list(PACKET.items()))))[
                "approval_digest"
            ], digest)
            self.assertEqual(run("dsh", PACKET, approved=True, approval_digest=digest)["reason"],
                             "ledger_approval_required")
            self.assertEqual(run("dsh", PACKET, approval_digest=digest)["reason"],
                             "approval_required")
            self.assertEqual(run("dsh", PACKET, approved=True)["reason"], "approval_required")
            for changed in ({**PACKET, field: PACKET[field] + " "} for field in PACKET):
                result = run("dsh", changed, approved=True, approval_digest=digest)
                self.assertEqual(result["reason"], "approval_mismatch")
            self.configure("zcode")
            self.assertEqual(run("zcode", PACKET, approved=True, approval_digest=digest)["reason"],
                             "approval_mismatch")
            self.configure()
            moved = self.bridge.with_name("replacement")
            shutil.copyfile(self.bridge, moved)
            moved.chmod(0o700)
            self.config.write_text(json.dumps({"version": 1, "providers": {"dsh": str(moved)}}))
            self.assertEqual(run("dsh", PACKET, approved=True, approval_digest=digest)["reason"],
                             "approval_mismatch")
            self.configure()
            self.write_bridge("print('{\"text\":\"new bytes\"}')\n")
            self.assertEqual(run("dsh", PACKET, approved=True, approval_digest=digest)["reason"],
                             "approval_mismatch")
            invoke.assert_not_called()

    def test_execution_uses_the_approved_bytes_even_if_installed_file_changes(self):
        self.configure()
        self.write_bridge("print('{\"text\":\"approved\"}')\n")
        invoke = external._invoke_bridge

        def replace_before_launch(bridge, wire, job):
            self.write_bridge("print('{\"text\":\"replaced\"}')\n")
            return invoke(bridge, wire, job)

        with patch.object(external, "_invoke_bridge", side_effect=replace_before_launch):
            self.assertEqual(self.approved_run()["text"], "approved")

    def test_environment_config_cannot_enable_bridge_and_manual_stays_available(self):
        self.configure()
        other_home = self.root / "other-home"
        other_home.mkdir()
        external.getpwuid.return_value.pw_dir = str(other_home)
        with patch.dict(os.environ, {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "HUNCHHIVE_EXTERNAL_CONFIG": str(self.config),
        }):
            result = run("dsh", PACKET, approved=True, approval_digest="anything")
        self.assertEqual(result["reason"], "manual_required")
        self.config.write_text("malformed")
        result = prepare("dsh", PACKET, manual=True)
        self.assertEqual(result["reason"], "manual_required")
        self.assertEqual(json.loads(result["text"].split("\n\n", 1)[1]), PACKET)

    def test_invalid_config_fails_closed(self):
        self.configure()
        self.write_bridge("raise AssertionError('must not execute')\n")
        outside = self.root / "project-command"
        configs = (
            "{",
            '{"version":1,"version":1,"providers":{}}',
            '{"version":true,"providers":{}}',
            '{"version":1,"providers":{"unknown":"/tmp/anything"}}',
            json.dumps({"version": 1, "providers": {"dsh": [str(self.bridge), "--yes"]}}),
            json.dumps({"version": 1, "providers": {"dsh": str(outside)}}),
            json.dumps({"version": 1, "providers": {"dsh": "bridges/review"}}),
            json.dumps({"version": 1, "providers": {"dsh": str(self.bridge) + " --yes"}}),
            json.dumps({"version": 1, "providers": {"dsh": str(self.bridge)}, "env": {}}),
        )
        with patch.object(external, "_invoke_bridge") as invoke:
            for config in configs:
                with self.subTest(config=config):
                    self.config.write_text(config, encoding="utf-8")
                    for result in (prepare("dsh", PACKET), run("dsh", PACKET, approved=True)):
                        self.assertEqual(result["reason"], "invalid_transport_config")
                        self.assertEqual(result["text"], "")
            invoke.assert_not_called()

    def test_config_and_bridge_cannot_be_indirect_or_group_writable(self):
        self.configure()
        self.write_bridge("raise AssertionError('must not execute')\n")
        for path, safe_mode in ((self.config, 0o600), (self.bridge, 0o700)):
            with self.subTest(path=path.name):
                path.chmod(safe_mode | 0o020)
                self.assertEqual(prepare("dsh", PACKET)["reason"], "invalid_transport_config")
                path.chmod(safe_mode)
                moved = path.with_name(path.name + ".moved")
                path.rename(moved)
                path.symlink_to(moved)
                self.assertEqual(prepare("dsh", PACKET)["reason"], "invalid_transport_config")
                path.unlink()
                os.link(moved, path)
                self.assertEqual(prepare("dsh", PACKET)["reason"], "invalid_transport_config")
                moved.unlink()
        bridges = self.bridge.parent
        moved = bridges.with_name("moved")
        bridges.rename(moved)
        bridges.symlink_to(moved, target_is_directory=True)
        self.assertEqual(prepare("dsh", PACKET)["reason"], "invalid_transport_config")

    def test_bad_bridge_responses_are_not_recorded_or_echoed(self):
        self.configure()
        for output in (
            b'{',
            b'{\"text\":\" \"}',
            b'{\"text\":\"valid\",\"text\":\"duplicate\"}',
            b'{\"text\":\"valid\",\"extra\":\"private\"}',
            b'{\"text\":\"valid\",\"actual_model\":null}',
            b'{\"text\":[\"private\"]}',
            b'{\"text\":\"\\ud800\"}',
            b'{\"text\":\"\xff\"}',
            b'{\"text\":\"valid\"} trailing logs',
        ):
            with self.subTest(output=output):
                self.write_bridge(f"import sys\nsys.stdout.buffer.write({output!r})\n")
                result = self.approved_run()
                self.assertEqual(result["reason"], "invalid_bridge_response")
                self.assertEqual(result["text"], "")

    def test_bridge_limits_and_failures(self):
        self.configure()
        with patch.object(external, "_invoke_bridge") as invoke:
            self.write_bridge("raise AssertionError('must not execute')\n")
            oversized = {**PACKET, "claim": "x" * (256 * 1024)}
            self.assertEqual(prepare("dsh", oversized)["reason"], "packet_too_large")
            self.assertEqual(run("dsh", oversized, approved=True)["reason"], "packet_too_large")
            invoke.assert_not_called()

        # Process startup uses part of the end-to-end deadline. These cases
        # check response classification, not how quickly the OS starts Python.
        for case, body, reason in (
            ("overflow", "import os\nos.write(1, b'x' * (256 * 1024 + 1))\n", "invalid_bridge_response"),
            ("exit", "import sys\nprint('private', file=sys.stderr)\nsys.exit(1)\n", "bridge_failed"),
            ("empty", "", "invalid_bridge_response"),
        ):
            with self.subTest(case=case, reason=reason):
                self.write_bridge(body)
                result = self.approved_run(timeout=10)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["text"], "")

    def test_one_second_deadline_interrupts_slow_bridge(self):
        self.configure()
        self.write_bridge("import time\ntime.sleep(60)\n")
        result = self.approved_run(timeout=1)
        self.assertEqual(result["reason"], "bridge_timeout")
        self.assertEqual(result["text"], "")
        task = self.hive.get(self.pid)["tasks"][result["id"]]
        self.assertEqual(task["timeout"], 1)
        self.assertTrue(task["local_exit"])

    def test_import_preserves_response_and_optional_model(self):
        text = "  The evidence does not support the stronger claim.\n"
        result = import_review(" Kimi Code ", text)
        self.assertEqual(result, {
            "status": "complete",
            "provider": "kimi-code",
            "text": text,
        })
        text_with_model = import_review(" ZCode ", text, actual_model="observed-model-id")
        self.assertEqual(text_with_model["status"], "complete")
        self.assertEqual(text_with_model["provider"], "zcode")
        self.assertEqual(text_with_model["actual_model"], "observed-model-id")

    def test_import_does_not_complete_without_a_review(self):
        for text in ("", " \t\n", None):
            with self.subTest(text=text):
                result = import_review("dsh", text)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["reason"], "empty_review")
        result = import_review("dsh", "Some review", actual_model=" ")
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["reason"], "invalid_model")


class LedgerReviewTests(_Fixture):
    def setUp(self):
        super().setUp()
        self.configure()
        self.marker = self.root / "invocations"
        self.write_bridge(
            "import json, sys\n"
            "packet = json.load(sys.stdin)\n"
            f"with open({str(self.marker)!r}, 'a') as f: f.write('call\\n')\n"
            "print(json.dumps({'text':'Check the controls.'}))\n")
        self.grant = dict(human=True, confirm_rights=True)
        self.stop = dict(human=True, confirmed_stopped=True)

    def preview(self):
        return controls.preview(*self.args, "dsh")

    def send(self, approval, **options):
        return controls.send(*self.args, "dsh", approval=approval, **self.grant, **options)

    def task(self):
        return self.hive.get(self.pid)["tasks"]["T0001"]

    def confirm(self):
        return controls.confirm(self.hive, self.pid, "T0001", **self.stop)

    def wait_for(self, condition):
        until = time.monotonic() + 8
        while not condition():
            if time.monotonic() > until:
                self.fail("timed out waiting for local bridge state")
            time.sleep(0.03)

    def slow_bridge(self, *, descendant=False):
        self.write_bridge(
            "import sys, os, time, subprocess, json\n"
            "json.load(sys.stdin)\n"
            "assert os.getpid() == os.getpgrp()\n"
            + ("subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
               if descendant else "")
            + f"with open({str(self.marker)!r}, 'w') as f: f.write(str(os.getpid()))\n"
            "time.sleep(30)\n")
        return self.preview()["approval_digest"]

    def test_cli_derives_current_packet_and_separates_manual_import(self):
        cli = parser()
        command = ["--home", str(self.hive.path)]
        args = [self.pid, self.lid, "1", "dsh"]
        preview = execute(cli.parse_args(command + ["external-preview"] + args))
        self.assertEqual(json.loads(preview["text"]), PACKET)
        review = command + ["external-review"] + args
        approval = ["--approval-digest", preview["approval_digest"]]
        for flags in ([], ["--human"], ["--confirm-rights"], ["other", "--human", "--confirm-rights"]):
            with self.assertRaises(ValueError):
                execute(cli.parse_args(review + flags + approval))
        self.assertFalse(self.marker.exists())
        result = execute(cli.parse_args(review + approval + ["--human", "--confirm-rights"]))
        self.assertEqual(result["status"], "complete")
        response = self.root / "answer"
        response.write_text("Manual opinion.")
        manual = execute(cli.parse_args(review + [str(response), "--import-answer"]))
        self.assertNotEqual(manual["review_id"], result["review_id"])
        for receipt in (result, manual):
            verdict = execute(cli.parse_args(command + ["adjudicate", self.pid, self.lid, "1",
                              receipt["review_id"], "no-objection", "Reviewed.", "--human"]))
            self.assertEqual(verdict["verdict"], "no-objection")
        self.assertEqual(manual["mode"], "import")
        self.assertEqual(self.marker.read_text(), "call\n")

    def test_both_complete_review_modes_reopen_every_presentable_state(self):
        for status in ("candidate", "endorsed", "finding"):
            for mode in ("bridge", "import"):
                with self.subTest(status=status, mode=mode):
                    with self.hive.transaction() as db:
                        p = self.hive.read(db, self.pid)
                        p["leads"][self.lid].update(status=status, reason="fixture")
                        self.hive.save(db, p, "fixture", "prepare status")
                    if mode == "bridge":
                        result = self.send(self.preview()["approval_digest"])
                    else:
                        result = controls.external_review(*self.args, import_review("dsh", "Check."))
                    lead = self.hive.get(self.pid)["leads"][self.lid]
                    self.assertEqual(result["status"], "complete")
                    self.assertEqual(lead["status"], "open")
                    self.assertEqual(lead["reason"], "外审意见待处理，需重新审议")
                    self.assertEqual(lead["external"][-1]["review_id"], result["review_id"])

    def test_material_corruption_and_failed_pid_commit_do_not_exec(self):
        self.write_bridge(f"open({str(self.marker)!r}, 'w').close()")
        approval = self.preview()["approval_digest"]
        source = self.hive.get(self.pid)["sources"][self.source]
        blob = self.hive.path / "blobs" / source["raw"]
        original = blob.read_bytes()
        blob.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            self.send(approval)
        blob.write_bytes(original)
        save = self.hive.save

        def fail_start(db, p, action, detail):
            save(db, p, action, detail)
            if action == "external-start":
                raise OSError("Cannot commit")

        with patch.object(self.hive, "save", fail_start):
            result = self.send(approval)
        self.assertEqual(result["reason"], "bridge_failed")
        self.assertEqual(result["delivery"], "not_sent")
        self.assertFalse(self.marker.exists())
        self.assertIsNone(self.task()["pid"])
        with self.assertRaises(ValueError):
            self.send(approval)
        self.hive.verify()

    def test_timeout_with_a_full_stdin_pipe_requires_settlement(self):
        self.write_bridge("import time\ntime.sleep(20)")
        evidence = [dict(self.spec["evidence"][0], text="x"*39000) for _ in range(6)]
        self.lid = self.hive.propose(self.pid, dict(self.spec, evidence=evidence))["id"]
        self.args = (self.hive, self.pid, self.lid, 1)
        preview = self.preview()
        result = self.send(preview["approval_digest"], timeout=2)
        self.assertEqual(result["reason"], "bridge_timeout")
        self.assertTrue(result["pending"])
        task = self.task()
        self.assertGreater(task["stdin_bytes"], 0)
        self.assertLessEqual(task["stdin_bytes"], len(preview["text"].encode()))
        self.assertTrue(task["local_exit"])
        self.assertEqual(task["status"], "interrupted")
        self.confirm()

    def test_limitations_and_multiple_evidence_are_derived_only_from_the_current_lead(self):
        with self.hive.transaction() as db:
            p = self.hive.read(db, self.pid)
            lead = p["leads"][self.lid]
            lead["evidence"].append(dict(self.spec["evidence"][0], text="Second row"))
            lead["card"] = dict(limitations=["First", "Second"], summary=["excluded"])
            self.hive.save(db, p, "fixture", "registered limitations")
        manual = controls.preview(*self.args, "dsh", manual=True)
        self.assertNotIn("approval_digest", manual)
        packet = json.loads(self.preview()["text"])
        self.assertEqual(packet, dict(PACKET, limitations="First\nSecond",
                                      evidence=PACKET["evidence"] + "\nSecond row"))
        self.assertFalse(self.marker.exists())

    def test_wrong_packet_lead_project_revision_provider_bridge_or_rights_never_launch(self):
        approval = self.preview()["approval_digest"]
        lid = self.hive.propose(self.pid, self.spec)["id"]
        other = self.hive.new("Other", dict(max_calls=3, max_workers=1, max_minutes=5), {})["id"]
        sid = self.hive.share(self.pid, other, self.source)["id"]
        other_lead = self.hive.propose(other, dict(self.spec, evidence=[
            dict(self.spec["evidence"][0], source=sid)]))["id"]
        with patch.object(external, "_invoke_bridge") as invoke:
            for k in PACKET:
                with self.assertRaises(ValueError):
                    self.send(approval, packet={**PACKET, k: "Unrelated"})
            for pid, lead in ((self.pid, lid), (other, other_lead)):
                with self.assertRaises(ValueError):
                    controls.send(self.hive, pid, lead, 1, "dsh", approval=approval, **self.grant)
            for missing in (dict(human=1, confirm_rights=True), dict(human=True, confirm_rights="yes")):
                with self.assertRaises(ValueError):
                    controls.send(*self.args, "dsh", approval=approval, **missing)
            self.configure("zcode")
            with self.assertRaises(ValueError):
                controls.send(*self.args, "zcode", approval=approval, **self.grant)
            self.configure()
            original = self.bridge.read_bytes()
            self.write_bridge("raise AssertionError")
            with self.assertRaises(ValueError):
                self.send(approval)
            self.bridge.write_bytes(original)
            with self.hive.transaction() as db:
                p = self.hive.read(db, self.pid)
                p["sources"][self.source]["license"] = "Changed permission"
                self.hive.save(db, p, "fixture", "permission changed")
            with self.assertRaises(ValueError):
                self.send(approval)
            approval = self.preview()["approval_digest"]
            self.hive.propose(self.pid, self.spec, lid=self.lid, version=1, reason="New revision")
            for version in (1, 2):
                with self.assertRaises(ValueError):
                    controls.send(self.hive, self.pid, self.lid, version, "dsh",
                                  approval=approval, **self.grant)
            invoke.assert_not_called()
        self.assertFalse(self.hive.get(self.pid)["tasks"])

    def test_only_one_concurrent_caller_and_no_replay(self):
        first, second = self.preview(), self.preview()
        self.assertNotEqual(first["request"]["nonce"], second["request"]["nonce"])
        approval = first["approval_digest"]
        barrier = threading.Barrier(4)

        def race():
            barrier.wait(timeout=5)
            try:
                return self.send(approval)["status"]
            except ValueError:
                return "refused"

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = [f.result() for f in [pool.submit(race) for _ in range(4)]]
        self.assertCountEqual(results, ["complete"] + ["refused"] * 3)
        with self.assertRaises(ValueError):
            self.send(approval)
        self.assertEqual(self.marker.read_text(), "call\n")
        self.assertEqual(self.task()["request"], first["request"])
        self.assertEqual(self.task()["request"]["invocations"], 1)
        self.assertEqual(self.task()["prompt"], first["request"]["packet_sha256"])
        self.assertEqual(self.task()["stdin_bytes"], len(first["text"].encode()))
        self.assertTrue(self.task()["attestation"]["confirm_rights"])
        self.hive.verify()

    def test_failure_consumes_request_and_cannot_echo_bridge_output(self):
        self.write_bridge("import sys\nsys.stdin.read()\nprint('sensitive',file=sys.stderr)\nsys.exit(4)")
        approval = self.preview()["approval_digest"]
        result = self.send(approval)
        self.assertTrue(result["pending"])
        self.assertEqual(result["reason"], "bridge_failed")
        task = self.task()
        self.assertEqual(task["exit_code"], 4)
        self.assertEqual(task["delivery"], "stdin_written")
        self.assertNotIn(b"sensitive", self.hive.load(task["receipt"]))
        self.assertEqual(self.confirm()["status"], "failed")
        with self.assertRaises(ValueError):
            self.send(approval)
        self.assertFalse(self.hive.get(self.pid)["leads"][self.lid]["external"])

    def test_paths_credentials_and_shell_bridge_refused(self):
        for text in (str(self.root / "secret"), "api_key=example", "Bearer example", "file:///fixture"):
            self.assertEqual(prepare("dsh", dict(PACKET, evidence=text))["text"], "")
            self.assertEqual(import_review("dsh", text)["text"], "")
        self.assertEqual(import_review("dsh", "Review", actual_model="sk-abcdefghijk")["text"], "")
        self.bridge.write_text("#!/bin/sh\nexit 1\n")
        self.assertEqual(self.preview()["reason"], "invalid_transport_config")
        self.assertFalse(self.hive.get(self.pid)["tasks"])

    def test_no_exec_before_pid_commit_and_resume_revokes_unused_preview(self):
        approval = self.preview()["approval_digest"]
        other = self.preview()["approval_digest"]
        start = controls._Job.started

        def pause_after_start(job, guard):
            start(job, guard)
            task = self.task()
            self.assertEqual(task["pid"], job.child)
            self.assertEqual(task["pid"], task["pgid"])
            self.assertFalse(self.marker.exists())
            self.hive.pause(self.pid)

        with patch.object(controls._Job, "started", pause_after_start):
            result = self.send(approval)
        self.assertEqual(result["status"], "cancelled")
        self.assertEqual(result["delivery"], "not_sent")
        self.assertFalse(self.marker.exists())
        self.assertTrue(self.task()["local_exit"])
        self.hive.resume(self.pid)
        with self.assertRaises(ValueError):
            self.send(other)

    def test_pause_kills_actual_process_group_and_keeps_remote_work_pending(self):
        approval = self.slow_bridge(descendant=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(self.send, approval, timeout=12)
            self.wait_for(lambda: self.marker.exists() and self.marker.stat().st_size)
            task = self.task()
            self.assertEqual(int(self.marker.read_text()), task["pgid"])
            self.assertEqual(os.getpgid(task["pid"]), task["pgid"])
            self.assertEqual(self.hive.pause(self.pid)["pending"], ["T0001"])
            result = f.result(timeout=6)
        self.assertEqual(result["status"], "cancelled")
        self.assertTrue(result["pending"])
        self.wait_for(lambda: external.gone(task["pgid"], group=True))
        self.assertEqual(self.task()["delivery"], "stdin_written")
        self.assertEqual(dispatch.recover(self.hive, self.pid)["pending"], ["T0001"])
        with self.assertRaises(ValueError):
            self.hive.resume(self.pid)
        with self.assertRaises(ValueError):
            controls.confirm(self.hive, self.pid, "T0001", human=True)
        with patch.object(external, "gone", return_value=False), self.assertRaises(ValueError):
            self.confirm()
        self.confirm()
        self.assertEqual(self.hive.resume(self.pid)["status"], "running")
        with self.assertRaises(ValueError):
            self.confirm()

    def test_withdrawal_kills_bridge_and_never_files_an_opinion(self):
        approval = self.slow_bridge()
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(self.send, approval, timeout=12)
            self.wait_for(self.marker.exists)
            self.hive.invalidate(self.pid, self.source, "withdrawn", "Fixture")
            result = f.result(timeout=6)
        self.assertEqual(result["status"], "cancelled")
        self.assertFalse(self.task()["valid"])
        self.assertTrue(external.gone(self.task()["pgid"], group=True))
        self.assertTrue(result["pending"])
        self.confirm()
        self.assertFalse(self.hive.get(self.pid)["leads"][self.lid]["external"])

    def test_worker_kill_leaves_receipt_and_pending_settlement(self):
        approval = self.slow_bridge()
        with ThreadPoolExecutor(max_workers=1) as pool:
            f = pool.submit(self.send, approval, timeout=12)
            self.wait_for(self.marker.exists)
            task = self.task()
            self.assertEqual(os.getpgid(task["pid"]), task["pgid"])
            import signal
            os.kill(task["pid"], signal.SIGKILL)
            result = f.result(timeout=6)
        self.assertTrue(result["pending"])
        self.assertEqual(result["reason"], "bridge_failed")
        self.assertTrue(self.task()["local_exit"])
        self.assertEqual(json.loads(self.hive.load(self.task()["receipt"]))["delivery"], "stdin_written")
        self.confirm()

    def test_dead_manager_cannot_orphan_bridge_or_recover_as_finished(self):
        approval = self.slow_bridge()
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from hunchhive import controls, external
from hunchhive.engine import Hive
external._account_home = lambda: Path(sys.argv[2])
controls.send(Hive(sys.argv[3]), sys.argv[4], sys.argv[5], 1, "dsh", approval=sys.argv[6],
              human=True, confirm_rights=True, timeout=15)
"""
        manager = subprocess.Popen([sys.executable, "-I", "-B", "-c", script,
                                    str(Path(__file__).resolve().parents[1]), str(self.home),
                                    str(self.hive.path), self.pid, self.lid, approval])
        try:
            self.wait_for(self.marker.exists)
            self.wait_for(lambda: self.task()["delivery"] == "stdin_written")
            task = self.task()
            self.assertEqual(task["manager"], manager.pid)
            with self.assertRaises(ValueError):
                self.confirm()
        finally:
            manager.kill()
            manager.wait(timeout=5)
        self.wait_for(lambda: external.gone(task["pgid"], group=True) and external.gone(task["supervisor"]))
        self.hive.pause(self.pid)
        self.assertEqual(dispatch.recover(self.hive, self.pid)["pending"], ["T0001"])
        with self.assertRaises(ValueError):
            self.hive.resume(self.pid)
        self.confirm()
        self.assertEqual(self.task()["outcome"], "manager_interrupted")
        self.assertEqual(self.task()["delivery"], "stdin_written")
        self.hive.resume(self.pid)
        self.hive.verify()


if __name__ == "__main__":
    unittest.main()
