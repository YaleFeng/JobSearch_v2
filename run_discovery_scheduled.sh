#!/usr/bin/env bash
set -u

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1
LOG_DIR="$PROJECT_DIR/logs"
LOCK_FILE="$PROJECT_DIR/.discovery.lock"
BROWSER_CACHE="${PLAYWRIGHT_BROWSERS_PATH:-${XDG_CACHE_HOME:-$HOME/.cache}/ms-playwright}"

if [[ "${1:-}" == "--check" ]]; then
    [[ -d "$PROJECT_DIR" ]] || { echo "Missing project directory: $PROJECT_DIR"; exit 1; }
    [[ -x "$PROJECT_DIR/.venv/bin/python" ]] || { echo "Missing project Python environment"; exit 1; }
    [[ -f "$PROJECT_DIR/discover.py" ]] || { echo "Missing discover.py"; exit 1; }
    "$PROJECT_DIR/.venv/bin/python" -c 'import playwright' \
        || { echo "Missing Playwright Python package"; exit 1; }
    find "$BROWSER_CACHE" -maxdepth 3 -type f -name chrome -perm -u+x -print -quit \
        | grep -q . || { echo "Missing Playwright Chromium browser"; exit 1; }
    echo "Scheduled discovery prerequisites: OK"
    exit 0
fi

mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/discovery-$(date +%Y-%m-%d).log"

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    printf '[%s] skipped: another discovery run is active\n' "$(date --iso-8601=seconds)" >>"$LOG_FILE"
    exit 0
fi

cd "$PROJECT_DIR" || exit 1
printf '[%s] scheduled discovery started\n' "$(date --iso-8601=seconds)" >>"$LOG_FILE"
.venv/bin/python -u discover.py "$@" >>"$LOG_FILE" 2>&1
STATUS=$?
printf '[%s] scheduled discovery finished (exit=%s)\n' \
    "$(date --iso-8601=seconds)" "$STATUS" >>"$LOG_FILE"
exit "$STATUS"
