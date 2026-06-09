#!/bin/sh
set -e

if [ "${WAIT_FOR_DB:-1}" = "1" ]; then
  echo "Waiting for database connection..."
  python - <<'PY'
import os
import time

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "kpijazan.settings")

import django

django.setup()

from django.db import connections

for attempt in range(30):
    try:
        connections["default"].ensure_connection()
    except Exception as exc:
        if attempt == 29:
            raise
        print(f"Database unavailable ({exc}). Retrying...", flush=True)
        time.sleep(2)
    else:
        print("Database connection ready.", flush=True)
        break
PY
fi

if [ "${RUN_MIGRATIONS:-1}" = "1" ]; then
  python manage.py migrate --noinput
fi

if [ "${COLLECT_STATIC:-1}" = "1" ]; then
  python manage.py collectstatic --noinput
fi

if [ "$#" -gt 0 ]; then
  exec "$@"
fi

exec gunicorn kpijazan.wsgi:application \
  --bind 0.0.0.0:${PORT:-8000} \
  --workers ${GUNICORN_WORKERS:-3} \
  --timeout ${GUNICORN_TIMEOUT:-120} \
  --access-logfile - \
  --error-logfile -
