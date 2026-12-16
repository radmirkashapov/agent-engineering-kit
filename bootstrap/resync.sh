#!/usr/bin/env sh
set -eu
REPOSITORY=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec python3 "$REPOSITORY/bootstrap/agent_kit.py" resync "$@"
