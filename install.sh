#!/bin/bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN_SCRIPT="$SCRIPT_DIR/run.sh"
LOG_FILE="$SCRIPT_DIR/check.log"

CRON_SCHEDULE="*/10 * * * *"
CRON_MARKER="# boat490-disruption-monitor"
CRON_ENTRY="$CRON_SCHEDULE $RUN_SCRIPT >> $LOG_FILE 2>&1 $CRON_MARKER"

if [ ! -f "$SCRIPT_DIR/disruptions.py" ]; then
    echo "Error: disruptions.py not found in $SCRIPT_DIR" >&2
    exit 1
fi

if [ ! -f "$RUN_SCRIPT" ]; then
    echo "Error: run.sh not found in $SCRIPT_DIR" >&2
    exit 1
fi

chmod +x "$RUN_SCRIPT"
touch "$LOG_FILE"

current_crontab="$(crontab -l 2>/dev/null || true)"

new_crontab="$(
    printf '%s\n' "$current_crontab" |
        grep -Fv "$CRON_MARKER"

    printf '%s\n' "$CRON_ENTRY"
)"

printf '%s\n' "$new_crontab" | crontab -

echo "Installed cron job:"
echo
echo "  $CRON_ENTRY"
echo
echo "The disruption checker will run every 10 minutes."
echo "Log file: $LOG_FILE"
