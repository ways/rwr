#!/usr/bin/env bash
# Copy the web app (repo root) into mobile/www, the Capacitor webDir.
# Embeds RWR_API_BASE from the repo .env into the bundled index.html.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
WEB_DIR="$HERE/www"

API_URL=""
if [ -f "$ROOT/.env" ]; then
  API_URL="$(grep -E '^RWR_API_BASE=' "$ROOT/.env" | tail -1 | cut -d= -f2- | xargs | tr -d "\"'" || true)"
fi

rm -rf "$WEB_DIR"
mkdir -p "$WEB_DIR"

cp "$ROOT/index.html" "$WEB_DIR/index.html"
if [ -n "$API_URL" ]; then
  sed -i "s#__RWR_API_BASE__#$API_URL#g" "$WEB_DIR/index.html"
  echo "Embedded RWR_API_BASE=$API_URL"
else
  echo "WARNING: RWR_API_BASE not set in $ROOT/.env -> app will use relative endpoints" >&2
fi
cp -r "$ROOT/fonts" "$WEB_DIR/fonts"
cp -r "$ROOT/sounds" "$WEB_DIR/sounds"
if [ -f "$ROOT/screenshot.png" ]; then cp "$ROOT/screenshot.png" "$WEB_DIR/screenshot.png"; fi
if [ -f "$ROOT/LICENSE" ]; then cp "$ROOT/LICENSE" "$WEB_DIR/LICENSE"; fi

echo "Web assets copied to $WEB_DIR"