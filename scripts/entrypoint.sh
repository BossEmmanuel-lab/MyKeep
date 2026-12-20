#!/bin/sh
set -e

python manage.py migrate --noinput

# Run daily tasks once per UTC day; checking hourly survives container restarts without duplicates
if [ "${ENABLE_DAILY_SCHEDULER:-true}" = "true" ]; then
  (
    STAMP_FILE="/app/data/.last_daily_run"
    while true; do
      TODAY="$(date -u +%Y-%m-%d)"
      LAST=""
      if [ -f "$STAMP_FILE" ]; then
        LAST="$(cat "$STAMP_FILE" 2>/dev/null || true)"
      fi
      if [ "$LAST" != "$TODAY" ]; then
        if python manage.py run_daily_tasks; then
          printf '%s' "$TODAY" > "$STAMP_FILE"
        fi
      fi
      sleep 3600
    done
  ) &
fi

exec gunicorn core.wsgi:application \
  --bind 0.0.0.0:8000 \
  --workers 2 \
  --threads 2 \
  --access-logfile - \
  --error-logfile -
