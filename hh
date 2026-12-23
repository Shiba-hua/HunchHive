#!/bin/sh
# Import the bundled package while preserving the caller's working directory.
exec python3 -I -B -c '
import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv.pop(1)).resolve().parent))
runpy.run_module("hunchhive", run_name="__main__", alter_sys=True)
' "$0" "$@"
