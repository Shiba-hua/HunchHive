"""Install either the standalone Codex skill or a local HunchHive marketplace."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile


SOURCE = Path(__file__).resolve().parent
SKILL = "skills/hunchhive/SKILL.md"
PLUGIN_MANIFEST = ".codex-plugin/plugin.json"
RUNTIME = (
    "hh",
    "LICENSE",
    "hunchhive/__init__.py",
    "hunchhive/__main__.py",
    "hunchhive/calibration.py",
    "hunchhive/catalog.py",
    "hunchhive/precision.py",
    "hunchhive/controls.py",
    "hunchhive/community.py",
    "hunchhive/dispatch.py",
    "hunchhive/desktop.py",
    "hunchhive/desktop.js",
    "hunchhive/engine.py",
    "hunchhive/evidence.py",
    "hunchhive/external.py",
    "hunchhive/forum.py",
    "hunchhive/presentation.py",
    "hunchhive/plots.py",
    "hunchhive/resources.py",
    "hunchhive/roles.py",
    "hunchhive/rights.py",
    "hunchhive/receipts.py",
    "hunchhive/revisions.py",
    "hunchhive/selection.py",
    "hunchhive/screening.py",
    "hunchhive/runtime.py",
    "hunchhive/store.py",
    "hunchhive/typeset.py",
    "hunchhive/math_assets/katex.css",
    "hunchhive/math_assets/katex.min.js",
    "hunchhive/math_assets/LICENSE.txt",
    "hunchhive/math_assets/math.css",
    "hunchhive/math_assets/math.js",
    "hunchhive/workbench.py",
    "hunchhive/board_assets/board.css",
    "hunchhive/board_assets/board.js",
    "hunchhive/board_assets/index.html",
    "hunchhive/catalog_assets/cover.svg",
    "hunchhive/catalog_assets/mark.svg",
    "hunchhive/catalog_assets/reader.css",
    "hunchhive/catalog_assets/reader.js",
)
MARKER = ".hunchhive-install.json"
MARKETPLACE = {
    "name": "hunchhive-local",
    "interface": {"displayName": "HunchHive Local"},
    "plugins": [
        {
            "name": "hunchhive",
            "source": {"source": "local", "path": "./plugins/hunchhive"},
            "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
            "category": "Productivity",
        }
    ],
}


class InstallError(Exception):
    pass


def git(*args: str) -> bytes:
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_NO_LAZY_FETCH": "1",
        "GIT_NO_REPLACE_OBJECTS": "1",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_TERMINAL_PROMPT": "0",
    }
    result = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", *args],
        cwd=SOURCE,
        env=env,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise InstallError(result.stderr.decode(errors="replace").strip() or "Git failed")
    return result.stdout


def package_files(plugin: bool) -> dict[str, bytes]:
    paths = (*RUNTIME, SKILL, PLUGIN_MANIFEST) if plugin else (*RUNTIME, SKILL)
    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").removesuffix(b"\n"))) != SOURCE:
        raise InstallError("Run the installer from a standalone HunchHive Git checkout.")

    entries = {}
    for entry in git("ls-files", "--stage", "-z", "--", *paths).split(b"\0"):
        if not entry:
            continue
        metadata, path = entry.split(b"\t", 1)
        mode, oid, stage = metadata.split()
        name = os.fsdecode(path)
        if mode not in (b"100644", b"100755") or stage != b"0":
            raise InstallError(f"Expected a tracked regular file without merge conflicts: {name}")
        entries[name] = oid.decode("ascii")

    missing = sorted(set(paths) - entries.keys())
    if missing:
        raise InstallError("Required files are missing from the Git index: " + ", ".join(missing))
    return {name: git("cat-file", "blob", entries[name]) for name in paths}


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def entry_type(path: Path) -> int | None:
    try:
        return stat.S_IFMT(path.lstat().st_mode)
    except FileNotFoundError:
        return None


def check_parents(prefix: Path, parent: Path, *, create: bool) -> bool:
    if create:
        prefix.mkdir(parents=True, exist_ok=True)
    directories = [prefix]
    for part in parent.relative_to(prefix).parts:
        directories.append(directories[-1] / part)
    for directory in directories:
        kind = entry_type(directory)
        if kind is None:
            if not create:
                return False
            directory.mkdir()
        elif kind != stat.S_IFDIR:
            raise InstallError(f"Expected a real directory: {directory}")
    return True


def inventory(root: Path, expected: dict | None = None) -> dict:
    entries = {}

    def inspect(directory: Path) -> None:
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix()
            if name == MARKER:
                continue
            if expected is not None and name not in expected:
                raise InstallError(f"Install contains an extra path: {path}")
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                entries[name] = "directory"
                inspect(path)
            elif stat.S_ISREG(mode):
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                entries[name] = [stat.S_IMODE(mode), digest]
            else:
                raise InstallError(f"Unexpected filesystem entry: {path}")

    inspect(root)
    return entries


def verified_install(target: Path, mode: str) -> dict | None:
    kind = entry_type(target)
    if kind is None:
        return None
    marker = target / MARKER
    if kind != stat.S_IFDIR or entry_type(marker) != stat.S_IFREG:
        raise InstallError(f"Refusing to replace or remove an unmanaged path: {target}")
    try:
        record = json.loads(marker.read_text(encoding="utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise InstallError(f"Invalid install record: {marker}") from exc
    if not isinstance(record, dict) or record.get("format") != 1 or record.get("mode") != mode:
        raise InstallError(f"Unrecognized install record: {marker}")
    entries = record.get("entries")
    if not isinstance(entries, dict) or inventory(target, entries) != entries:
        raise InstallError(f"Install contains changed or extra files. Move them to safety first: {target}")
    return record


def build(stage: Path, files: dict[str, bytes], plugin: bool) -> Path:
    runtime = stage / "plugins" / "hunchhive" if plugin else stage
    for name, content in files.items():
        destination = runtime / ("SKILL.md" if not plugin and name == SKILL else name)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(content)
        destination.chmod(0o755 if name == "hh" else 0o644)
    if plugin:
        marketplace = stage / ".agents" / "plugins" / "marketplace.json"
        marketplace.parent.mkdir(parents=True)
        write_json(marketplace, MARKETPLACE)
        marketplace.chmod(0o644)
    return runtime


def doctor(runtime: Path, isolated_home: Path) -> None:
    isolated_home.mkdir()
    env = {"HOME": str(isolated_home), "PATH": os.environ.get("PATH", os.defpath)}
    result = subprocess.run(
        [sys.executable, "-E", "-s", "-B", "-m", "hunchhive", "doctor"],
        cwd=runtime,
        env=env,
        check=False,
    )
    if result.returncode:
        raise InstallError(f"HunchHive doctor failed with exit status {result.returncode}.")


def apply(target: Path, mode: str, files: dict[str, bytes] | None) -> None:
    lock = target.parent / f".{target.name}.install-lock"
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise InstallError(f"Another installation may be in progress: {lock}") from exc
    try:
        current = verified_install(target, mode)
        if files is None:
            if current is not None:
                with tempfile.TemporaryDirectory(
                    prefix=f".{target.name}-", dir=target.parent
                ) as scratch:
                    target.rename(Path(scratch) / "removed")
            return

        scratch = Path(tempfile.mkdtemp(prefix=f".{target.name}-", dir=target.parent))
        stage = scratch / "stage"
        previous = scratch / "previous"
        try:
            runtime = build(stage, files, mode == "plugin")
            record = {"format": 1, "mode": mode, "entries": inventory(stage)}
            doctor(runtime, scratch / "home")
            if inventory(stage) != record["entries"] or entry_type(stage / MARKER) is not None:
                raise InstallError("HunchHive doctor modified the package directory.")
            if current == record:
                print(f"Already installed at {target}")
                return
            write_json(stage / MARKER, record)

            if verified_install(target, mode) != current:
                raise InstallError(f"Installation changed while preparing an update: {target}")
            if current is not None:
                target.rename(previous)
            try:
                stage.rename(target)
            except BaseException:
                if previous.exists():
                    previous.rename(target)
                raise
            if previous.exists():
                shutil.rmtree(previous)
            print(f"Installed at {target}")
        finally:
            # Preserve the previous version if moving it back failed.
            if not previous.exists():
                shutil.rmtree(scratch)
    finally:
        lock.rmdir()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", type=Path, help="Installation prefix (defaults to the home directory)")
    parser.add_argument("--plugin", action="store_true", help="Prepare a separate local marketplace")
    parser.add_argument("--uninstall", action="store_true", help="Remove this installer's managed files")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        parser.error("Python 3.11 or later is required")
    if args.plugin and args.prefix is None:
        parser.error("--plugin requires an explicit --prefix")

    try:
        requested = args.prefix.expanduser() if args.prefix is not None else Path.home()
        if requested.is_symlink():
            raise InstallError(f"Installation prefix must be a real directory: {requested}")
        prefix = requested.resolve()
        mode = "plugin" if args.plugin else "skill"
        target = (
            prefix / "hunchhive-marketplace"
            if args.plugin
            else prefix / ".agents" / "skills" / "hunchhive"
        )
        files = None if args.uninstall else package_files(args.plugin)
        if check_parents(prefix, target.parent, create=not args.uninstall):
            apply(target, mode, files)
        if args.uninstall:
            print(f"Removed managed installation if present at {target}")
        return 0
    except (InstallError, OSError) as exc:
        print(f"hunchhive install: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
