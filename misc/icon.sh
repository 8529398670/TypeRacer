#!/usr/bin/env bash
# Renders misc/icon.svg to static/icon.png (512px). The server builds the
# favicon, home-screen icons and web manifest from static/icon.png
# (app/core/brand.py), so this is the only file to regenerate.
# Needs rsvg-convert (brew install librsvg).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
rsvg-convert -w 512 -h 512 "$here/icon.svg" -o "$here/../static/icon.png"
echo "Wrote static/icon.png"
