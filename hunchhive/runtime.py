"""Run one tool-free Codex turn and accept a single JSON object."""

import json
import math
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit


_POLL_SECONDS = 0.3
_CHUNK_BYTES = 64 * 1024
_MAX_EVENT_BYTES = 2 * 1024 * 1024
_MAX_STREAM_BYTES = 8 * 1024 * 1024
_MAX_LOGIN_BYTES = 16 * 1024
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_USAGE_KEYS = {
    "input_tokens", "cached_input_tokens", "cache_write_input_tokens",
    "output_tokens", "reasoning_output_tokens",
}
_CONFIG = (
    'model_provider="openai"',
    'service_tier="default"',
    'approval_policy="never"',
    'history.persistence="none"',
    'project_doc_max_bytes=0',
    'project_root_markers=[]',
    'web_search="disabled"',
    'features.shell_tool=false',
    'features.unified_exec=false',
    'features.shell_snapshot=false',
    'features.memories=false',
    'features.apps=false',
    'features.plugins=false',
    'features.multi_agent=false',
    'features.multi_agent_v2=false',
    'features.computer_use=false',
    'features.hooks=false',
    'features.view_image=false',
    'otel.log_user_prompt=false',
    'feedback.enabled=false',
    'analytics.enabled=false',
)


class _Stop(Exception):
    def __init__(self, reason: str, status: str = "failed"):
        self.reason = reason
        self.status = status


def _identifier(value):
    return isinstance(value, str) and _IDENTIFIER.fullmatch(value) is not None


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _finite_float(literal):
    value = float(literal)
    # parse_float receives exponents as well as parse_constant's special values.
    if not math.isfinite(value):
        raise ValueError()
    return value


def _json_object(text, reason):
    try:
        value = json.loads(
            text, object_pairs_hook=_unique_keys,
            parse_float=_finite_float, parse_constant=_finite_float,
        )
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, RecursionError):
        raise _Stop(reason) from None


class _Turn:
    def __init__(self):
        self.thread = None
        self.model = None
        self.usage = {}
        self.result = None
        self.started = False
        self.completed = False
        self.envelope = []
        self.active_items = {}
        self.closed_items = set()

    def feed(self, line):
        try:
            event = _json_object(line.decode("utf-8"), "invalid_event_json")
        except UnicodeError:
            raise _Stop("invalid_event_json") from None
        kind = event.get("type")
        if len(self.envelope) < 64:
            self.envelope.append(kind if _identifier(kind) else "other")
        if not isinstance(kind, str) or self.completed:
            raise _Stop("invalid_event_sequence")
        if kind == "item.completed" and isinstance(event.get("item"), dict) and event["item"].get("type") == "error":
            reason = ("configuration_error" if "unrecognized configuration settings" in
                      str(event["item"].get("message", "")) else "codex_error")
            raise _Stop(reason)
        if kind in ("error", "turn.failed"):
            raise _Stop("codex_error")
        if kind == "thread.started" and self.thread is None:
            thread = event.get("thread_id")
            if not _identifier(thread) or event.keys() - {"type", "thread_id", "model"}:
                raise _Stop("invalid_thread")
            self._record_model(event)
            self.thread = thread
        elif kind == "turn.started" and self.thread is not None and not self.started:
            if event.keys() - {"type", "model"}:
                raise _Stop("invalid_turn")
            self._record_model(event)
            self.started = True
        elif kind in ("item.started", "item.updated", "item.completed") and self.started:
            self._item(kind, event)
        elif kind == "turn.completed" and self.started:
            self._finish(event)
        else:
            raise _Stop("invalid_event_sequence")

    def _record_model(self, event):
        if "model" not in event:
            return
        model = event["model"]
        if not _identifier(model) or self.model not in (None, model):
            raise _Stop("invalid_model_metadata")
        self.model = model

    def _item(self, kind, event):
        item = event.get("item")
        if not isinstance(item, dict) or event.keys() - {"type", "item"}:
            raise _Stop("invalid_item")
        item_type = item.get("type")
        if item_type == "error":
            raise _Stop("codex_error")
        if item_type not in ("agent_message", "reasoning"):
            raise _Stop("disallowed_item")
        item_id = item.get("id")
        allowed_keys = {"type", "id", "text"}
        if item_type == "agent_message":
            allowed_keys.add("phase")
        phase = item.get("phase")
        if (not _identifier(item_id) or not isinstance(item.get("text"), str)
                or item.keys() - allowed_keys or phase not in (None, "commentary", "final_answer")):
            raise _Stop("invalid_item")

        identity = (item_type, phase)
        active = self.active_items.get(item_id)
        if item_id in self.closed_items or (active is not None and active != identity):
            raise _Stop("invalid_event_sequence")
        if kind == "item.started" and active is None:
            self.active_items[item_id] = identity
        elif kind == "item.updated" and active is not None:
            return
        elif kind == "item.completed":
            self.active_items.pop(item_id, None)
            self.closed_items.add(item_id)
            if item_type == "agent_message" and phase != "commentary":
                if self.result is not None:
                    raise _Stop("multiple_final_messages")
                result = _json_object(item["text"], "invalid_final_json")
                # Escaped, unpaired surrogates parse in Python but cannot round-trip as UTF-8.
                try:
                    json.dumps(result, ensure_ascii=False).encode("utf-8")
                except (UnicodeError, RecursionError):
                    raise _Stop("invalid_final_json") from None
                self.result = result
        else:
            raise _Stop("invalid_event_sequence")

    def _finish(self, event):
        if event.keys() - {"type", "usage", "model"} or self.active_items:
            raise _Stop("invalid_turn")
        usage = event.get("usage")
        if (not isinstance(usage, dict) or usage.keys() - _USAGE_KEYS
                or not {"input_tokens", "output_tokens"} <= usage.keys()
                or any(type(count) is not int or count < 0 for count in usage.values())):
            raise _Stop("invalid_usage")
        self._record_model(event)
        self.usage = usage
        if self.result is None:
            raise _Stop("missing_final_message")
        self.completed = True

    def require_completed(self):
        if not self.completed:
            raise _Stop("incomplete_turn")


def _launch_settings(temp_dir, model, effort):
    path = os.pathsep.join(
        entry for entry in os.get_exec_path() if os.path.isabs(entry)
    )
    executable = shutil.which("codex", path=path) if path else None
    if executable is None:
        raise _Stop("codex_not_found")

    # Preserve the existing login location, with no credentials or config
    # overrides from the parent environment.
    home = Path.home()
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex").resolve()
    env = {
        "PATH": path, "HOME": str(home), "CODEX_HOME": str(codex_home),
        "TMPDIR": str(temp_dir), "RUST_LOG": "off",
    }
    # Respect managed forward proxies, never import embedded credentials or API endpoints.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name)
        if value:
            try:
                u = urlsplit(value)
                if (u.scheme in ("http", "https", "socks5", "socks5h") and u.hostname and
                        u.username is None and u.password is None and not u.query and not u.fragment and
                        u.path in ("", "/") and u.port != 0):
                    env[name] = value
            except ValueError:
                continue
    args = [
        executable, "exec", "--ignore-user-config",
        "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only", "-m", model,
    ]
    overrides = (
        *_CONFIG, f'model_reasoning_effort="{effort}"',
        f"log_dir={json.dumps(str(temp_dir / 'logs'))}",
        f"sqlite_home={json.dumps(str(temp_dir))}",
    )
    for setting in overrides:
        args.extend(("-c", setting))
    args.extend(("--json", "-"))
    return args, env


def _check_cancelled(cancelled):
    try:
        stop = cancelled()
    except Exception:
        raise _Stop("callback_error") from None
    if stop:
        raise _Stop("cancelled", "cancelled")


def _exchange(process, payload, feed, deadline, cancelled, *,
              event_limit=_MAX_EVENT_BYTES, stream_limit=_MAX_STREAM_BYTES,
              on_eof=lambda: None):
    """Multiplex stdin and stdout so either pipe can stall without blocking cancellation."""
    remaining_prompt = memoryview(payload)
    pending = b""
    stream_bytes = 0
    next_check = 0.0
    with selectors.DefaultSelector() as selector:
        if process.stdin is not None:
            os.set_blocking(process.stdin.fileno(), False)
            selector.register(process.stdin, selectors.EVENT_WRITE)
        os.set_blocking(process.stdout.fileno(), False)
        selector.register(process.stdout, selectors.EVENT_READ)
        while True:
            now = time.monotonic()
            if now >= next_check:
                _check_cancelled(cancelled)
                next_check = time.monotonic() + _POLL_SECONDS
            now = time.monotonic()
            if now >= deadline:
                raise _Stop("timeout", "timeout")
            wait = min(next_check, deadline) - now
            if not selector.get_map():
                try:
                    return process.wait(timeout=max(0, wait))
                except subprocess.TimeoutExpired:
                    continue
            for key, mask in selector.select(max(0, wait)):
                if mask == selectors.EVENT_WRITE:
                    try:
                        count = os.write(key.fd, remaining_prompt[:_CHUNK_BYTES])
                    except BlockingIOError:
                        continue
                    except BrokenPipeError:
                        raise _Stop("stdin_closed") from None
                    remaining_prompt = remaining_prompt[count:]
                    if not remaining_prompt:
                        selector.unregister(key.fileobj)
                        key.fileobj.close()
                    continue
                try:
                    chunk = os.read(key.fd, _CHUNK_BYTES)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    if pending:
                        feed(pending)
                    on_eof()
                    continue
                stream_bytes += len(chunk)
                lines = (pending + chunk).split(b"\n")
                pending = lines.pop()
                if stream_bytes > stream_limit or len(pending) > event_limit:
                    raise _Stop("output_limit")
                for line in lines:
                    if len(line) > event_limit:
                        raise _Stop("output_limit")
                    feed(line)


def _kill_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # On macOS a sandbox can return EPERM for a group whose members
        # have already exited. Still reap the leader and handle a live one.
        if process.poll() is None:
            process.kill()
            process.wait()
            raise _Stop("group_cleanup_error") from None
    process.wait()


def _spawn(args, cwd, env, *, stdin, stderr):
    try:
        return subprocess.Popen(
            args, cwd=cwd, env=env, stdin=stdin, stdout=subprocess.PIPE,
            stderr=stderr, start_new_session=True, bufsize=0,
        )
    except OSError:
        raise _Stop("spawn_error") from None


def _confirm_login(executable, cwd, env, deadline, cancelled):
    lines = []
    with _spawn(
        [executable, "login", "status"], cwd, env,
        stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    ) as process:
        success = False
        try:
            code = _exchange(
                process, b"", lines.append, deadline, cancelled,
                event_limit=_MAX_LOGIN_BYTES, stream_limit=_MAX_LOGIN_BYTES,
            )
            if code != 0 or b"\n".join(lines).strip() != b"Logged in using ChatGPT":
                raise _Stop("subscription_login_required")
            success = True
        finally:
            if not success:
                _kill_group(process)


def call(
    prompt: str, model: str, *, effort: str = "medium", timeout: float = 180.0,
    on_start=lambda pid: None, cancelled=lambda: False,
) -> dict:
    """Return sanitized status and metadata, plus the decoded object on success."""
    start = time.monotonic()
    turn = _Turn()
    status = "failed"
    reason = "runtime_error"
    requested_model = model if _identifier(model) else ""
    returncode = None
    try:
        if not requested_model:
            raise _Stop("invalid_model")
        if effort not in _EFFORTS:
            raise _Stop("invalid_effort")
        if (type(timeout) not in (int, float) or timeout <= 0
                or timeout > sys.float_info.max or not math.isfinite(timeout)):
            raise _Stop("invalid_timeout")
        if not isinstance(prompt, str) or not prompt.strip():
            raise _Stop("invalid_prompt")
        try:
            payload = prompt.encode("utf-8")
        except UnicodeError:
            raise _Stop("invalid_prompt") from None
        _check_cancelled(cancelled)
        deadline = start + timeout
        with tempfile.TemporaryDirectory(prefix="hunchhive-", dir="/tmp") as directory:
            temp_dir = Path(directory)
            cwd = temp_dir / "work"
            cwd.mkdir()
            args, env = _launch_settings(temp_dir, model, effort)
            if time.monotonic() >= deadline:
                raise _Stop("timeout", "timeout")
            _confirm_login(args[0], cwd, env, deadline, cancelled)
            _check_cancelled(cancelled)
            if time.monotonic() >= deadline:
                raise _Stop("timeout", "timeout")
            with _spawn(
                args, cwd, env, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ) as process:
                success = False
                try:
                    try:
                        on_start(process.pid)
                    except Exception:
                        raise _Stop("callback_error") from None
                    returncode = _exchange(
                        process, payload, turn.feed, deadline, cancelled,
                        on_eof=turn.require_completed,
                    )
                    if returncode != 0:
                        raise _Stop("nonzero_exit")
                    success = True
                finally:
                    if not success:
                        _kill_group(process)
                status, reason = "complete", "ok"
    except _Stop as exc:
        status, reason = exc.status, exc.reason
    except (KeyboardInterrupt, SystemExit):
        status, reason = "cancelled", "interrupted"
    except Exception:
        # Never attach an exception, the CLI's stderr, or the raw JSONL to a result.
        status, reason = "failed", "runtime_error"

    return {
        "status": status,
        "reason": reason,
        "result": turn.result if status == "complete" else None,
        "thread": turn.thread,
        "usage": turn.usage,
        "requested_model": requested_model,
        "actual_model": turn.model,
        "elapsed": time.monotonic() - start,
        "events": turn.envelope,
        "returncode": returncode,
    }
