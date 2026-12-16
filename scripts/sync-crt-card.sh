#!/bin/bash
# The YouTube widget embeds the 3D CRT card. The card is authored in doc-client
# (apps/doc-client/static/crt-tv-player.html) and copied here so the widget is
# same-origin (the hub is deployed on a different host). Same rule as the
# walkman card: run this after every change to the doc-client card or the
# crt-tv glTF, then rebuild/deploy.
set -euo pipefail
SRC="${DOC_CLIENT_STATIC:-$(cd "$(dirname "$0")/../../doc-client/static" && pwd)}"
STATIC="$(cd "$(dirname "$0")/.." && pwd)/app/static"
DST="$STATIC/crt"
VENDOR="$STATIC/vendor"
mkdir -p "$DST/models" "$VENDOR"
cp "$SRC/model-viewer.min.js" "$VENDOR/"
cp "$SRC/models/studio.hdr" "$VENDOR/"
cp "$SRC/models/crt-tv-v1-lite.glb" "$DST/models/"
if [ -f "$SRC/models/crt-poster.webp" ]; then
  cp "$SRC/models/crt-poster.webp" "$DST/poster.webp"
fi
sed -e 's#/static/model-viewer.min.js#/static/vendor/model-viewer.min.js#g' \
    -e 's#/static/models/crt-tv-v1-lite.glb#/static/crt/models/crt-tv-v1-lite.glb#g' \
    -e 's#/static/models/studio.hdr#/static/vendor/studio.hdr#g' \
    -e 's#/static/models/crt-poster.webp#/static/crt/poster.webp#g' \
    "$SRC/crt-tv-player.html" > "$DST/player.html"
echo "synced CRT card → $DST/player.html"
