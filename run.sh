#!/usr/bin/env bash
# Linux/macOS: creates a venv on first run, then opens Tuneget+. Needs python3 and ffmpeg.
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt; }
exec .venv/bin/python -m tuneget "${@:-ui}"
