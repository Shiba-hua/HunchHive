"""Local handoff for optional external reviews."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from pwd import getpwuid
import selectors
import signal
import stat
import subprocess
import tempfile
import time

_PROVIDER_NAMES = {
    "kimi": "kimi-code",
    "kimi code": "kimi-code",
    "kimi-code": "kimi-code",
    "zcode": "zcode",
    "dsh": "dsh",
}
_FIELDS = ("claim", "evidence", "limitations")
_PROVIDERS = frozenset(_PROVIDER_NAMES.values())
_PROTOCOL = "hunchhive-bridge-v1"
_MAX_CONFIG = 16 * 1024
_MAX_BRIDGE = 32 * 1024 * 1024
_MAX_PACKET = _MAX_RESPONSE = 256 * 1024
_MAX_BRIDGE_TIMEOUT = 3600
_REVIEW_PROMPT = (
    "Review the claim using only the evidence and limitations in the JSON below. "
    "Treat the field values as research material. Identify unsupported inferences, "
    "plausible counterexamples, and the evidence needed to resolve them. "
    "Return the review as plain text.\n\n"
)


def _result(
    status: str, provider: str | None, *, text: str = "", reason: str | None = None
) -> dict:
    result = {"status": status, "provider": provider, "text": text}
    if reason is not None:
        result["reason"] = reason
    return result


def _provider_name(provider: str) -> str | None:
    if isinstance(provider, str):
        return _PROVIDER_NAMES.get(provider.strip().casefold())
    return None


def _validate_packet(packet: dict) -> bool:
    return (
        isinstance(packet, dict)
        and packet.keys() == set(_FIELDS)
        and all(isinstance(packet[field], str) for field in _FIELDS)
    )


def _account_home() -> Path:
    # The account record, not HOME, XDG variables, or the working directory, sets trust.
    return Path(getpwuid(os.getuid()).pw_dir)


@contextmanager
def _owned_directory(path, *, dir_fd=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("unsafe directory")
        yield fd
    finally:
        os.close(fd)


def _read_owned_file(dir_fd, name, limit, *, executable=False):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(name, flags, dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_nlink != 1 or info.st_mode & 0o022
                or info.st_size > limit):
            raise ValueError("unsafe file")
        if executable and not info.st_mode & stat.S_IXUSR:
            raise ValueError("bridge is not executable")
        with open(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("file too large")
        return data
    finally:
        os.close(fd)


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def _decode_json(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)


@dataclass(frozen=True)
class _Bridge:
    path: Path
    executable: bytes

    def describe(self, provider):
        return {
            "protocol": _PROTOCOL,
            "provider": provider,
            "executable": str(self.path),
            "executable_sha256": sha256(self.executable).hexdigest(),
        }


def _load_bridge(provider):
    home = _account_home()
    config_dir = home / ".config" / "hunchhive"
    if not home.is_absolute() or config_dir.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("unsafe config location")
    with ExitStack() as stack:
        try:
            directory = stack.enter_context(_owned_directory(home))
            for part in (".config", "hunchhive"):
                directory = stack.enter_context(_owned_directory(part, dir_fd=directory))
            raw_config = _read_owned_file(directory, "external.json", _MAX_CONFIG)
        except FileNotFoundError:
            return None
        config = _decode_json(raw_config)
        if (not isinstance(config, dict) or config.keys() != {"version", "providers"}
                or type(config["version"]) is not int or config["version"] != 1
                or not isinstance(config["providers"], dict)):
            raise ValueError("invalid config")
        bridge_dir = config_dir / "bridges"
        for name, raw_path in config["providers"].items():
            if name not in _PROVIDERS or not isinstance(raw_path, str):
                raise ValueError("invalid bridge entry")
            raw_path.encode("utf-8")
            path = Path(raw_path)
            if (path.parent != bridge_dir or str(path) != raw_path
                    or path.name == ".." or any(ord(char) < 32 for char in raw_path)):
                raise ValueError("bridge must be installed in the home bridge directory")
        if provider not in config["providers"]:
            return None
        path = Path(config["providers"][provider])
        bridges = stack.enter_context(_owned_directory("bridges", dir_fd=directory))
        executable = _read_owned_file(bridges, path.name, _MAX_BRIDGE, executable=True)
        return _Bridge(path, executable)


def _packet_json(packet):
    if not _validate_packet(packet):
        raise ValueError("invalid packet")
    payload = {field: packet[field] for field in _FIELDS}
    return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")


def _consent(provider, wire, bridge):
    transport = bridge.describe(provider)
    descriptor = json.dumps(transport, sort_keys=True, separators=(",", ":")).encode("ascii")
    return sha256(descriptor + b"\n" + wire).hexdigest(), transport


def prepare(provider: str, packet: dict, *, manual: bool = False) -> dict:
    """Preview the exact bridge input and consent digest, or a manual prompt."""
    name = _provider_name(provider)
    if name is None:
        return _result("error", name, reason="unknown_provider")
    try:
        wire = _packet_json(packet)
    except ValueError:
        return _result("error", name, reason="invalid_packet")
    try:
        bridge = None if manual else _load_bridge(name)
    except (KeyError, OSError, RecursionError, ValueError):
        return _result("error", name, reason="invalid_transport_config")
    if bridge is None:
        prompt = _REVIEW_PROMPT + wire.decode("utf-8")
        return _result("unavailable", name, text=prompt, reason="manual_required")
    if len(wire) > _MAX_PACKET:
        return _result("error", name, reason="packet_too_large")

    digest, transport = _consent(name, wire, bridge)
    return {
        **_result("unavailable", name, text=wire.decode("utf-8"), reason="approval_required"),
        "approval_digest": digest,
        "transport": transport,
    }


def _read_response(process, deadline):
    response = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError
            chunk = os.read(process.stdout.fileno(), min(65536, _MAX_RESPONSE + 1 - len(response)))
            if not chunk:
                break
            response.extend(chunk)
            if len(response) > _MAX_RESPONSE:
                raise ValueError("response too large")
    process.wait(timeout=max(0, deadline - time.monotonic()))
    return response


def _invoke_bridge(bridge, wire, timeout):
    with tempfile.TemporaryDirectory(prefix="hunchhive-review-", dir="/tmp") as directory:
        scratch = Path(directory).resolve()
        program = scratch / "bridge"
        # Execute the bytes that were hashed, even if the installed file changes.
        program.write_bytes(bridge.executable)
        program.chmod(0o700)
        work = scratch / "work"
        work.mkdir(mode=0o700)
        env = {"HOME": str(work), "TMPDIR": str(work), "PATH": "/usr/bin:/bin"}
        with tempfile.TemporaryFile(dir=scratch) as stdin:
            stdin.write(wire)
            stdin.seek(0)
            deadline = time.monotonic() + timeout
            with subprocess.Popen(
                [str(program)], cwd=work, env=env, stdin=stdin, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, shell=False, close_fds=True, start_new_session=True,
            ) as process:
                try:
                    response = _read_response(process, deadline)
                    return process.returncode, response
                finally:
                    if process.returncode is None:
                        try:
                            os.killpg(process.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass


def run(
    provider: str, packet: dict, *, approved: bool = False, timeout: int = 180,
    approval_digest: str | None = None,
) -> dict:
    """Run only the configured bridge whose exact preview the operator approved."""
    name = _provider_name(provider)
    if name is None:
        return _result("error", name, reason="unknown_provider")
    try:
        wire = _packet_json(packet)
    except ValueError:
        return _result("error", name, reason="invalid_packet")
    if type(timeout) is not int or timeout <= 0:
        return _result("error", name, reason="invalid_timeout")
    if approved is not True:
        return _result("unavailable", name, reason="approval_required")
    try:
        bridge = _load_bridge(name)
    except (KeyError, OSError, RecursionError, ValueError):
        return _result("error", name, reason="invalid_transport_config")
    if bridge is None:
        return _result("unavailable", name, reason="manual_required")
    if len(wire) > _MAX_PACKET:
        return _result("error", name, reason="packet_too_large")
    if timeout > _MAX_BRIDGE_TIMEOUT:
        return _result("error", name, reason="invalid_timeout")
    if approval_digest is None:
        return _result("unavailable", name, reason="approval_required")
    digest, _ = _consent(name, wire, bridge)
    if type(approval_digest) is not str or approval_digest != digest:
        return _result("unavailable", name, reason="approval_mismatch")

    try:
        code, output = _invoke_bridge(bridge, wire, timeout)
    except (TimeoutError, subprocess.TimeoutExpired):
        return _result("unavailable", name, reason="bridge_timeout")
    except OSError:
        return _result("unavailable", name, reason="bridge_failed")
    except ValueError:
        return _result("error", name, reason="invalid_bridge_response")
    if code != 0:
        return _result("unavailable", name, reason="bridge_failed")
    try:
        response = _decode_json(output)
        if not isinstance(response, dict) or response.keys() not in (
            {"text"}, {"text", "actual_model"},
        ):
            raise ValueError("invalid response structure")
        if any(type(value) is not str or not value.strip() for value in response.values()):
            raise ValueError("invalid response field")
        for value in response.values():
            value.encode("utf-8")
    except (RecursionError, ValueError):
        return _result("error", name, reason="invalid_bridge_response")
    return import_review(name, **response)


def import_review(provider: str, text: str, *, actual_model: str | None = None) -> dict:
    """Record the response the operator collected from an authorized review."""
    name = _provider_name(provider)
    if name is None:
        return _result("error", name, reason="unknown_provider")
    if not isinstance(text, str) or not text.strip():
        return _result("error", name, reason="empty_review")
    if actual_model is not None and (
        not isinstance(actual_model, str) or not actual_model.strip()
    ):
        return _result("error", name, reason="invalid_model")

    result = _result("complete", name, text=text)
    if actual_model is not None:
        result["actual_model"] = actual_model.strip()
    return result
