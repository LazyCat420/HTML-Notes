#!/bin/bash
# ============================================================
# HTML-Notes Engine — Build & Deploy to Synology NAS
#
# Thin wrapper — all logic lives in ../../deploy-kit/lib.sh
# ============================================================

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
IMAGE_NAME="html-notes"
DISPLAY_NAME="📝 HTML-Notes Engine"

EXTRA_SSH_SYNC() {
  local key_file="${DEPLOY_COMPOSE_ROOT:-/volume1/docker}/scraper-service/scraper-api.key"
  local env_file="${DEPLOY_COMPOSE_DIR}/.env"
  info "Syncing SCRAPER_API_KEY from scraper-service (if present)..."
  local status
  status=$(ssh "$DEPLOY_SSH_HOST" "sh -s -- '${key_file}' '${env_file}'" <<'EOF'
set -eu
k="$1"
f="$2"
if [ -e "$k" ] && [ ! -r "$k" ]; then
  echo "ERROR: scraper-api.key exists but is not readable" >&2
  exit 1
fi
umask 077
touch "$f"
rc=0
grep -v '^SCRAPER_API_KEY=' "$f" > "${f}.tmp" || rc=$?
if [ "$rc" -gt 1 ]; then
  rm -f "${f}.tmp"
  exit "$rc"
fi
val=""
if [ -s "$k" ]; then
  val="$(tr -d '\r\n' < "$k" | tr -d '[:space:]')"
fi
if [ -n "$val" ]; then
  if [ -s "${f}.tmp" ] && [ -n "$(tail -c 1 "${f}.tmp")" ]; then
    printf '\n' >> "${f}.tmp"
  fi
  printf 'SCRAPER_API_KEY=%s\n' "$val" >> "${f}.tmp"
  chmod 600 "${f}.tmp"
  mv "${f}.tmp" "$f"
  chmod 600 "$f"
  echo "synced"
else
  chmod 600 "${f}.tmp"
  mv "${f}.tmp" "$f"
  chmod 600 "$f"
  echo "cleared"
fi
EOF
  ) || return $?
  if [ "$status" = "synced" ]; then
    ok "SCRAPER_API_KEY synced to remote .env"
  else
    warn "No non-empty scraper-api.key found; cleared any stale SCRAPER_API_KEY"
  fi
}

source "${SCRIPT_DIR}/../../deploy-kit/lib.sh"
