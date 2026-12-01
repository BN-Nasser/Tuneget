#!/usr/bin/env bash
# Builds the self-contained payload tree that the deb installs to /opt/tuneget.
# Wheels are pinned to noble's Python 3.12 on x86_64 so this works on any host.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf payload
python3 -m pip install --quiet --no-cache-dir --only-binary=:all: \
  --python-version 3.12 --implementation cp --abi cp312 \
  --platform manylinux_2_17_x86_64 \
  --target payload/lib "yt-dlp>=2025.1.1" "spotdl>=4.2.0" "PyQt6>=6.6" "PyQt6-WebEngine>=6.6"
cp -r tuneget payload/lib/tuneget
cat > "payload/tuneget+" <<'LAUNCHER'
#!/bin/sh
PYTHONPATH=/opt/tuneget/lib exec /usr/bin/python3 -m tuneget "$@"
LAUNCHER
chmod 755 "payload/tuneget+"
du -sh payload
