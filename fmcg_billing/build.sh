#!/usr/bin/env bash
# Render build script
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
# Optional: create the first admin from environment variables
# (set DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL, DJANGO_SUPERUSER_PASSWORD)
if [[ -n "${DJANGO_SUPERUSER_USERNAME:-}" ]]; then
  python manage.py createsuperuser --no-input || true
fi
# Optional: load demo data once (set LOAD_DEMO=1)
if [[ "${LOAD_DEMO:-0}" == "1" ]]; then
  python manage.py load_demo
fi
