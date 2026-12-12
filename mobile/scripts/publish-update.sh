#!/usr/bin/env bash
# Publish one Eagle Live OTA update to the self-hosted expo-updates server Eagle Eye uses (utopia-fleet eagle/mobile/update-server/server.mjs,
# port 8473 on Ra; UTO-13905). Same release layout as that server's own build.sh: $EAGLE_MOBILE_DIR/releases/<dir>/{release.json,dist/}.
# The server serves the newest release whose runtimeVersion matches the phone's, so Eagle Live's runtime ("eagle-live-N", app.config.ts)
# keeps its releases apart from Eagle Eye's. Runs on the update server's host, from a COPY of mobile/ (node_modules never in the checkout).
#   publish-update.sh [mobile-dir]      env: EAGLE_MOBILE_DIR (default ~/.local/share/eagle-mobile, the server's dir)
# A native change (the Expo fingerprint moved) needs a new APK and a bumped runtimeVersion: this refuses to publish it as an update (exit 3).
set -euo pipefail
SRC="$(realpath "${1:-$(dirname "$0")/..}")"
DIR="${EAGLE_MOBILE_DIR:-$HOME/.local/share/eagle-mobile}"
SHA="$(git -C "$SRC" rev-parse HEAD)"
WORK="$DIR/work-eagle-live"; mkdir -p "$DIR/releases" "$WORK"
if ls "$DIR/releases" 2>/dev/null | grep -q -- "^live-.*-${SHA:0:12}\$"; then echo "release for ${SHA:0:12} exists"; exit 0; fi
rsync -a --delete --exclude node_modules --exclude dist --exclude android --exclude ios --exclude .expo "$SRC/" "$WORK/"
cd "$WORK"
[ -d node_modules ] && cmp -s package-lock.json node_modules/.lock-hash.json 2>/dev/null || { npm ci --no-audit --no-fund --loglevel=error; cp package-lock.json node_modules/.lock-hash.json; }
export VIZIER_BUILD_SHA="${VIZIER_BUILD_SHA:-$(git -C "$SRC" rev-parse --short=12 HEAD:mobile/src 2>/dev/null || echo "${SHA:0:12}")}" VIZIER_BUILT_AT="$(date -u +%FT%TZ)"
RUNTIME="$(npx expo config --json --type public | node -pe 'String(JSON.parse(require("fs").readFileSync(0,"utf8")).runtimeVersion)')"
case "$RUNTIME" in eagle-live-*) ;; *) echo "runtimeVersion '$RUNTIME' is not namespaced eagle-live-N: it could be served to Eagle Eye" >&2; exit 2 ;; esac
FP="$(npx fingerprint fingerprint:generate --platform android 2>/dev/null | node -pe 'JSON.parse(require("fs").readFileSync(0,"utf8")).hash')"
PREV="$DIR/fingerprint-$RUNTIME"
if [ -f "$PREV" ] && [ "$(cat "$PREV")" != "$FP" ]; then
  echo "NATIVE CHANGE: fingerprint $FP differs from runtime $RUNTIME's $(cat "$PREV"). Build a new APK and bump runtimeVersion. Not publishing." >&2; exit 3
fi
rm -rf dist; npx expo export --platform android --output-dir dist >/dev/null
N=$(( $(ls "$DIR/releases" | grep -c '^live-' || true) + 1 )); ID_DIR="live-$(printf '%04d' "$N")-${SHA:0:12}"
mkdir -p "$DIR/releases/$ID_DIR"; cp -r dist "$DIR/releases/$ID_DIR/dist"
H="$(printf '%s' "$SHA:$RUNTIME:$VIZIER_BUILT_AT" | sha1sum | cut -c1-32)"
UUID="${H:0:8}-${H:8:4}-${H:12:4}-${H:16:4}-${H:20:12}"
npx expo config --json --type public > "$DIR/releases/$ID_DIR/expo-config.json"
node -e '
const fs=require("fs"),[,dir,id,commit,runtime,fp]=process.argv;
const cfg=JSON.parse(fs.readFileSync(dir+"/expo-config.json","utf8"));
fs.writeFileSync(dir+"/release.json",JSON.stringify({id,app:"eagle-live",commit,runtimeVersion:runtime,fingerprint:fp,createdAt:new Date().toISOString(),dir:require("path").basename(dir),expoConfig:cfg},null,1));
' "$DIR/releases/$ID_DIR" "$UUID" "$SHA" "$RUNTIME" "$FP"
rm "$DIR/releases/$ID_DIR/expo-config.json"
[ -f "$PREV" ] || printf %s "$FP" > "$PREV"
echo "released $UUID commit ${SHA:0:12} runtime $RUNTIME build $VIZIER_BUILD_SHA -> $ID_DIR"
