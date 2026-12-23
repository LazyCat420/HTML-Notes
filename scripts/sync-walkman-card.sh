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

corner_lookup = re.compile(
    r"\$\(\s*['\"]cornerGrip['\"]\s*\)|"
    r"document\s*\.\s*(?:getElementById|querySelector)\(\s*['\"]#?cornerGrip['\"]\s*\)",
    re.S,
)
mv_lookup = re.compile(
    r"document\s*\.\s*(?:getElementById|querySelector)\(\s*['\"]#?(?:mv|model-viewer)['\"]\s*\)|"
    r"\bmodel-viewer\b|\bmodelViewer\b",
    re.S,
)
aliases = {}

def kind(expr):
    expr = expr.strip()
    if re.fullmatch(r"[A-Za-z_$][\w$]*", expr):
        return aliases.get(expr, "mv" if expr == "mv" else "other")
    if corner_lookup.search(expr):
        return "corner"
    if mv_lookup.search(expr) or re.search(r"^\s*mv\b", expr):
        return "mv"
    return "other"

decls = re.findall(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*([^;]+);", text, re.S)
for _ in range(3):
    for name, expr in decls:
        aliases[name] = kind(expr)

targets = []
for match in re.finditer(
    r"(?P<target>document\s*\.\s*(?:getElementById|querySelector)\s*\([^)]*\)|\$\([^)]*\)|[A-Za-z_$][\w$]*)"
    r"\s*(?:\?\.|\.)\s*addEventListener\s*\(\s*['\"]pointerdown['\"]",
    text,
    re.S,
):
    targets.append(match.group("target"))
resolved = [kind(target) for target in targets]
if "mv" in resolved:
    print("refusing to sync walkman card: upstream still resizes from the model-viewer body", file=sys.stderr)
    sys.exit(1)
if "corner" not in resolved:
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
