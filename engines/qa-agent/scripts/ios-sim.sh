#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../../.." && pwd)"
export PYTHONPATH="$ROOT/engines/qa-agent${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m src.cli "$@"
