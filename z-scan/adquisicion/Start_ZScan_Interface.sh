#!/usr/bin/env bash
# Z-scan v0.3.1: root Python 3.10, with no Anaconda/AppData/PATH fallback.
set -euo pipefail
task_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
task_python="${ZSCAN_PYTHON:-/c/Python 3.10/python.exe}"
cd -- "$task_dir"
case "${task_python,,}" in
  *appdata*) printf '%s\n' 'AppData Python is excluded.' >&2; exit 1 ;;
esac
if [[ ! -f "$task_python" ]]; then
  printf 'Root Python 3.10 was not found: %s\n' "$task_python" >&2
  exit 1
fi
# Keep standard libraries and installed packages in the selected root prefix.
"$task_python" -E -s tools/check_runtime.py
if [[ "${1:-}" == "--check" ]]; then
  exec "$task_python" -E -s run_gui.py --version
fi
exec "$task_python" -E -s run_gui.py "$@"
