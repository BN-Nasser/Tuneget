#!/usr/bin/env bash
# Builds and uploads the Tuneget+ source package to ppa:bn-nasser/apps.
# Run on Mohamed's machine (the one holding the bn-nasser GPG key and dput config).
# First time only: sudo apt install devscripts debhelper dput python3-pip
set -euo pipefail
cd "$(dirname "$0")/.."
VERSION=1.2.1-0ubuntu1
UPSTREAM=1.2.1
for t in debuild dput gpg python3; do
  command -v "$t" >/dev/null || { echo "Missing tool: $t (see the header comment)"; exit 1; }
done
KEYID="${GPG_KEYID:-$(gpg --list-secret-keys --with-colons | awk -F: '/^sec/{print $5; exit}')}"
[ -n "$KEYID" ] || { echo "No secret GPG key found on this machine."; exit 1; }
echo "Signing with GPG key: $KEYID"
bash packaging/build-payload.sh
chmod +x debian/rules
if [ -f "../tuneget_${UPSTREAM}.orig.tar.gz" ]; then
  echo "Reusing existing ../tuneget_${UPSTREAM}.orig.tar.gz (same orig must be kept for re-uploads)."
  debuild -S -sd -k"$KEYID"
else
  debuild -S -sa -k"$KEYID"
fi
dput ppa:bn-nasser/apps "../tuneget_${VERSION}_source.changes"
