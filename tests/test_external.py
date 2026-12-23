import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from hunchhive import external
from hunchhive.external import import_review, prepare, run


PACKET = {
    "claim": "分离变量后，效果仍然存在。",
    "evidence": 'Two repeats.\n"Keep these quotes." $(echo literal)',
    "limitations": "",
}
PROVIDERS = ("kimi-code", "zcode", "dsh")


class ExternalReviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        self.home = self.root / "home"
        self.home.mkdir()
        self.config_dir = self.home / ".config" / "hunchhive"
        self.config = self.config_dir / "external.json"
        self.bridge = self.config_dir / "bridges" / "review"
        self.enterContext(patch.object(external, "getpwuid"))
        external.getpwuid.return_value.pw_dir = str(self.home)

    def configure(self, provider="dsh"):
        self.bridge.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(json.dumps({
            "version": 1,
            "providers": {provider: str(self.bridge)},
        }), encoding="utf-8")

    def write_bridge(self, body):
        self.bridge.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
        self.bridge.chmod(0o700)

    def approved_run(self, provider="dsh", **options):
        preview = prepare(provider, PACKET)
        return run(provider, PACKET, approved=True, approval_digest=preview["approval_digest"],
                   **options)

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
            preview = prepare(" Kimi Code ", PACKET)
            self.assertEqual(preview["reason"], "approval_required")
            self.assertEqual(preview["transport"]["provider"], "kimi-code")
            self.assertEqual(preview["transport"]["executable"], str(self.bridge))
            self.assertEqual(json.loads(preview["text"]), PACKET)
            self.assertEqual(prepare("dsh", PACKET)["reason"], "manual_required")
            result = run("kimi", PACKET, approved=True, approval_digest=preview["approval_digest"])
        self.assertEqual(result, {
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

        def replace_before_launch(bridge, wire, timeout):
            self.write_bridge("print('{\"text\":\"replaced\"}')\n")
            return invoke(bridge, wire, timeout)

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

        for body, reason in (
            ("import os\nos.write(1, b'x' * (256 * 1024 + 1))\n", "invalid_bridge_response"),
            ("import time\ntime.sleep(60)\n", "bridge_timeout"),
            ("import sys\nprint('private', file=sys.stderr)\nsys.exit(1)\n", "bridge_failed"),
            ("", "invalid_bridge_response"),
        ):
            with self.subTest(reason=reason):
                self.write_bridge(body)
                result = self.approved_run(timeout=1)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["text"], "")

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


if __name__ == "__main__":
    unittest.main()
