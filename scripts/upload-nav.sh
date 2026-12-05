#!/bin/bash
# Copy the walking maps from the installed Shortest Path Forever addon to the server, for routes and
# the /admin 圖資 panel (server/app/navdata.py). They are that addon's data (GPL-3.0-or-later),
# used on this server only: they never go into this repository.
# Usage: scripts/upload-nav.sh [user@host]   (host as for deploy-server.sh: AH_DEPLOY_HOST or .deploy-host)
# The addon folder defaults to the macOS Forever client's; NAV_ADDON overrides it.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST="${1:-${AH_DEPLOY_HOST:-$(cat .deploy-host 2>/dev/null || true)}}"
[ -n "$HOST" ] || { echo "usage: scripts/upload-nav.sh user@host   (or put user@host in .deploy-host)"; exit 1; }
ADDON="${NAV_ADDON:-/Applications/World of Warcraft/_forever_/Interface/AddOns/ShortestPathForever}"
[ -f "$ADDON/Nav/Nav0.lua" ] || { echo "no walking maps in $ADDON/Nav (is Shortest Path Forever installed?)"; exit 1; }
DEST=/opt/adventure-hub/data/nav
VERSION=$(sed -n 's/^## Version: *//p' "$ADDON/ShortestPathForever.toc" | tr -d '\r')
BUILD=$(sed -n 's/^-- Source: local [^ ]* \([0-9.]*\),.*/\1/p' "$ADDON/Nav/Nav0.lua" | head -1)
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)

ssh -o BatchMode=yes "$HOST" "mkdir -p $DEST/Nav.new"
rsync -az --delete --include '*.lua' --exclude '*' "$ADDON/Nav/" "$HOST:$DEST/Nav.new/"
printf '{"addon": "Shortest Path Forever", "addon_version": "%s", "client_build": "%s", "uploaded_at": "%s", "from": "installed addon"}\n' \
  "$VERSION" "$BUILD" "$NOW" | ssh -o BatchMode=yes "$HOST" "cat > $DEST/source.json.new"
# swapped in whole, so the server never reads half an upload
ssh -o BatchMode=yes "$HOST" "set -e; cd $DEST; rm -rf Nav.old; [ -d Nav ] && mv Nav Nav.old || true; mv Nav.new Nav; \
  mv source.json.new source.json; rm -rf Nav.old; chown -R adventure-hub:adventure-hub $DEST 2>/dev/null || true"
echo "walking maps from Shortest Path Forever $VERSION (client $BUILD) uploaded; see /admin → 圖資"
