"""Local handoff for optional external reviews."""

from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
from pwd import getpwuid
import re
import selectors
import signal
import stat
import subprocess
import sys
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


# Reject obvious local paths and credentials in both directions. This is
# defense in depth. The operator must still review the exact exported text.
_SENSITIVE = re.compile(
    r"(?i)(?:file:/{1,3}|/(?:users|home|tmp|private|var|etc|opt|root)/|(?:^|[\s=:\"'(<])(?:~/|/[^/\s]|[a-z]:[\\/]|\.\.?/)"
    r"|https?://[^/\s]+@|(?:api[_-]?key|authorization|token|password|secret|signature)\s*[:=]"
    r"|(?:api[_-]?key|token|secret|password)[\x22\x27]\s*:|bearer\s+\S+|(?:sk-|gh[pousr]_|github_pat_|AKIA)[\w-]{8,}"
    r"|-----BEGIN [^\n]*PRIVATE KEY|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f])"
)


def _validate_packet(packet: dict) -> bool:
    return (
        isinstance(packet, dict)
        and packet.keys() == set(_FIELDS)
        and all(type(packet[k]) is str and not _SENSITIVE.search(packet[k]) for k in _FIELDS)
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
            "location_sha256": sha256(os.fsencode(self.path)).hexdigest(),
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
        if executable.startswith(b"#!"):
            interpreter = executable.split(b"\n", 1)[0][2:].strip()
            if not re.fullmatch(rb"/[^\s]+/python[0-9.]*", interpreter):
                raise ValueError("unsupported interpreter")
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
    """Local formatting only. This checksum cannot authorize a transfer."""
    name = _provider_name(provider)
    if name is None:
        return _result("error", name, reason="unknown_provider")
    try:
        wire = _packet_json(packet)
    except ValueError:
        return _result("error", name, reason="invalid_packet")
    if len(wire) > _MAX_PACKET:
        return _result("error", name, reason="packet_too_large")
    try:
        bridge = None if manual else _load_bridge(name)
    except (KeyError, OSError, RecursionError, ValueError):
        return _result("error", name, reason="invalid_transport_config")
    if bridge is None:
        prompt = _REVIEW_PROMPT + wire.decode("utf-8")
        return _result("unavailable", name, text=prompt, reason="manual_required")
    digest, transport = _consent(name, wire, bridge)
    return {
        **_result("unavailable", name, text=wire.decode("utf-8"), reason="approval_required"),
        "approval_digest": digest,
        "transport": transport,
    }


def run(
    provider: str, packet: dict, *, approved: bool = False, timeout: int = 180,
    approval_digest: str | None = None,
) -> dict:
    """Legacy, diagnostic only. All sends require the ledger in controls.send."""
    name = _provider_name(provider)
    if name is None:
        return _result("error", name, reason="unknown_provider")
    if not _validate_packet(packet):
        return _result("error", name, reason="invalid_packet")
    if type(timeout) is not int or not 1 <= timeout <= _MAX_BRIDGE_TIMEOUT:
        return _result("error", name, reason="invalid_timeout")
    if approved is not True:
        return _result("unavailable", name, reason="approval_required")
    preview = prepare(name, packet)
    if "approval_digest" not in preview:
        return dict(preview, text="")
    if approval_digest is None:
        return _result("unavailable", name, reason="approval_required")
    if type(approval_digest) is not str or approval_digest != preview["approval_digest"]:
        return _result("unavailable", name, reason="approval_mismatch")
    return _result("unavailable", name, reason="ledger_approval_required")


def _response(name, output):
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

    if (_SENSITIVE.search(text) or (actual_model is not None and
            (_SENSITIVE.search(actual_model) or
             not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", actual_model.strip())))):
        return _result("error", name, reason="invalid_bridge_response")
    result = _result("complete", name, text=text)
    if actual_model is not None:
        result["actual_model"] = actual_model.strip()
    return result


class Cancelled(Exception):
    """The ledger no longer allows this request."""


def gone(pid, *, group=False):
    """Only ESRCH proves absence. Never signal a PID recovered from storage."""
    if type(pid) is not int or pid <= 1:
        return False
    try:
        (os.killpg if group else os.kill)(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        pass
    return False


def _kill_group(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


# exec preserves the PID and session. An interrupted reservation or a lost
# manager closes the pipe without ever allowing the bridge program to run.
_GATE = """import os, sys
if os.read(0, 1) != b'!':
    sys.exit(1)
os.execv(sys.argv[1], sys.argv[1:])
"""


def _supervise(image_fd, input_fd, deadline):
    """Independent parent and reaper. Manager death closes control stdin."""
    import shutil
    with tempfile.TemporaryDirectory(prefix="hunchhive-review-", dir="/tmp") as directory:
        scratch = Path(directory).resolve()
        program = scratch / "bridge"
        with os.fdopen(image_fd, "rb") as image, program.open("xb") as executable:
            shutil.copyfileobj(image, executable)
        program.chmod(0o700)
        work = scratch / "work"
        work.mkdir(mode=0o700)
        env = {"HOME": str(work), "TMPDIR": str(work), "PATH": "/usr/bin:/bin"}
        child = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", "-c", _GATE, str(program)],
            cwd=work, env=env, stdin=input_fd, stderr=subprocess.DEVNULL,
            shell=False, close_fds=True, start_new_session=True,
        )
        try:
            os.close(input_fd)
            # Only this header precedes bridge stdout. The gate is still closed.
            print(child.pid, flush=True)
            with selectors.DefaultSelector() as watch:
                watch.register(0, selectors.EVENT_READ)
                while child.poll() is None:
                    if time.monotonic() >= deadline or watch.select(0.05):
                        return 1
            return child.returncode if child.returncode >= 0 else 128 - child.returncode
        finally:
            # Include descendants even if the group leader exited first.
            _kill_group(child.pid)
            child.wait(timeout=2)


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    return left


def _exchange(guard, pipe, wire, deadline, job):
    with selectors.DefaultSelector() as poll:
        poll.register(guard.stdout, selectors.EVENT_READ)
        while not poll.select(min(0.1, _remaining(deadline))):
            job.check()
        header = guard.stdout.readline(32)
        if not re.fullmatch(rb"[1-9][0-9]*\n", header):
            raise OSError
        child = int(header)
        if child <= 1 or os.getpgid(child) != child:
            raise OSError
        job.child = child
        job.started(guard.pid)
        os.set_blocking(pipe.fileno(), False)
        poll.register(pipe, selectors.EVENT_WRITE)
        output = bytearray()
        data = memoryview(b"!" + wire)
        while poll.get_map():
            job.check()
            if guard.poll() is not None and guard.returncode != 0 and not gone(child, group=True):
                raise OSError
            for key, _ in poll.select(min(0.1, _remaining(deadline))):
                if key.fileobj is pipe:
                    # A short nonblocking write serialized with pause/revision.
                    count = job.write(pipe.fileno(), data[:16384])
                    data = data[count:]
                    if not data:
                        poll.unregister(pipe)
                        pipe.close()
                        job.delivered()
                else:
                    part = os.read(key.fd, 65536)
                    if not part:
                        poll.unregister(guard.stdout)
                    output.extend(part)
                    if len(output) > _MAX_RESPONSE:
                        raise ValueError
        return guard.wait(timeout=_remaining(deadline)), output


def _invoke_bridge(bridge, wire, job):
    deadline = job.deadline
    job.check()
    with ExitStack() as stack:
        image = stack.enter_context(tempfile.TemporaryFile(dir="/tmp"))
        image.write(bridge.executable)
        image.seek(0)
        r, w = os.pipe()
        reader = stack.enter_context(os.fdopen(r, "rb"))
        writer = stack.enter_context(os.fdopen(w, "wb", buffering=0))
        job.check()
        guard = subprocess.Popen(
            [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve()),
             str(image.fileno()), str(r), str(deadline + 1)],
            pass_fds=(r, image.fileno()), cwd="/", env={"PATH": "/usr/bin:/bin"},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True, shell=False,
        )
        job.guard = guard.pid
        try:
            reader.close()
            return _exchange(guard, writer, wire, deadline, job)
        finally:
            guard.stdin.close()
            writer.close()
            guard.stdout.close()
            try:
                job.exit_code = guard.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            if job.child and not gone(job.child, group=True):
                # Backup if the reaper itself died. No signalling on recovery.
                _kill_group(job.child)
            job.exited = guard.poll() is not None and (
                gone(job.child, group=True) if job.child else False)


def _review(provider, bridge, wire, job):
    """Only called after controls has durably consumed a single request."""
    try:
        code, output = _invoke_bridge(bridge, wire, job)
    except Cancelled:
        return _result("cancelled", provider, reason="cancelled")
    except (TimeoutError, subprocess.TimeoutExpired):
        return _result("unavailable", provider, reason="bridge_timeout")
    except OSError:
        return _result("unavailable", provider, reason="bridge_failed")
    except ValueError:
        return _result("error", provider, reason="invalid_bridge_response")
    if code != 0 or not job.exited:
        return _result("unavailable", provider, reason="bridge_failed")
    return _response(provider, output)


if __name__ == "__main__":
    raise SystemExit(_supervise(int(sys.argv[1]), int(sys.argv[2]), float(sys.argv[3])))
