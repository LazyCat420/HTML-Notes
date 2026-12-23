#!/bin/bash
# The mini music player widget embeds the 3D walkman card. The card is authored
# in doc-client (apps/doc-client/static/walkman-player.html) and copied here so
# the widget is same-origin: the html-notes app is deployed on a different host
# from the hub, and a hostname-derived URL would point at the wrong box.
#
# Run this after every change to the doc-client card, then rebuild/deploy.
set -euo pipefail
SRC="${DOC_CLIENT_STATIC:-$(cd "$(dirname "$0")/../../doc-client/static" && pwd)}"
STATIC="$(cd "$(dirname "$0")/.." && pwd)/app/static"
DST="$STATIC/walkman"
VENDOR="$STATIC/vendor"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT
sed -e 's#/static/model-viewer.min.js#/static/vendor/model-viewer.min.js#g' \
    -e 's#/static/models/player-body-v3-lite.glb#/static/walkman/models/player-body-v3-lite.glb#g' \
    -e 's#/static/models/studio.hdr#/static/vendor/studio.hdr#g' \
    -e 's#/static/models/walkman-poster.webp#/static/walkman/poster.webp#g' \
    "$SRC/walkman-player.html" > "$TMP"
if ! grep -q 'id="cornerGrip"' "$TMP"; then
  echo "refusing to sync walkman card: $SRC/walkman-player.html has no #cornerGrip" >&2
  exit 1
fi
if grep -Eq "mv[[:space:]]*\.[[:space:]]*addEventListener\([[:space:]]*['\"]pointerdown['\"]" "$TMP"; then
  echo "refusing to sync walkman card: upstream still resizes from the model-viewer body" >&2
  exit 1
fi
if ! grep -Eq "(^|[^A-Za-z0-9_])(grip|cornerGrip|handle)[^=;]*\.[[:space:]]*addEventListener\([[:space:]]*['\"]pointerdown['\"]" "$TMP"; then
  echo "refusing to sync walkman card: no pointerdown resize handler is registered on #cornerGrip" >&2
  exit 1
fi
mkdir -p "$DST/models" "$VENDOR"
cp "$SRC/model-viewer.min.js" "$VENDOR/"
cp "$SRC/models/studio.hdr" "$VENDOR/"
cp "$SRC/models/player-body-v3-lite.glb" "$DST/models/"
if [ -f "$SRC/models/walkman-poster.webp" ]; then
  cp "$SRC/models/walkman-poster.webp" "$DST/poster.webp"
fi
mv "$TMP" "$DST/player.html"
trap - EXIT
echo "synced walkman card → $DST/player.html"
