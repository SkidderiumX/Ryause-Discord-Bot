#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo "Creating virtualenv..."
  python3 -m venv .venv
fi

. .venv/bin/activate
pip install --disable-pip-version-check -q -r requirements.txt

if [ "${1:-}" = "--check" ]; then
  python -m ryause_bot --check
else
  python -m ryause_bot
fi
