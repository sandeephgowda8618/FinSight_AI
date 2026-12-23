#!/bin/sh
# Explicitly target a new or ledger-managed development/test database.
set -eu
: "${DATABASE_URL:?Set DATABASE_URL to a development or test database}"
cd "$(dirname "$0")/../apps/api"
if [ -x ../../.venv/bin/python ]; then
    exec ../../.venv/bin/python -m app.migrate
fi
exec python -m app.migrate
