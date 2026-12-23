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
if ! python3 - "$TMP" <<'PY'
import re
import sys

text = open(sys.argv[1], encoding="utf-8").read()
if 'id="cornerGrip"' not in text:
    print("refusing to sync walkman card: upstream has no #cornerGrip", file=sys.stderr)
    sys.exit(1)
if re.search(r'\bmv\s*(?:\?\.|\.)\s*addEventListener\s*\(\s*[\'"]pointerdown[\'"]', text, re.S):
    print("refusing to sync walkman card: upstream still resizes from the model-viewer body", file=sys.stderr)
    sys.exit(1)
if not re.search(r'\b(?:grip|cornerGrip|handle)\s*(?:\?\.|\.)\s*addEventListener\s*\(\s*[\'"]pointerdown[\'"]', text, re.S):
    print("refusing to sync walkman card: no pointerdown resize handler is registered on #cornerGrip", file=sys.stderr)
    sys.exit(1)
PY
then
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
