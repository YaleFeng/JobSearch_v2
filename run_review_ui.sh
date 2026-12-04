#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1

cd "$PROJECT_DIR"
exec .venv/bin/python review_ui.py "$@"
