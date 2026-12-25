#!/bin/zsh
cd "$(dirname "$0")"
export PULSE_PORT="${PULSE_PORT:-8765}"
exec ./.venv/bin/python server.py
