#!/bin/sh
# Install / update the official Grass Linux package from the grass.io private update list.
# --build: during image build (exits on error); otherwise on startup (continues existing version on error).
# Unpacking the package (dpkg-deb -x): it installs its dependencies from the Dockerfile, so no need for the dpkg database.
MANIFEST=https://files.grass.io/file/grass-extension-upgrades/desktop-installer-latest.json
VERFILE=/usr/lib/grass-desktop/.lapios-version
MODE=${1:-}
TMP=
fail() { echo "Grass update: $*"; [ -n "$TMP" ] && rm -rf "$TMP"; [ "$MODE" = "--build" ] && exit 1; exit 0; }

info=$(curl -fsSL --max-time 30 "$MANIFEST") || fail "The update list is unavailable"
parsed=$(printf '%s' "$info" | python3 -c '
import json, sys
d = json.load(sys.stdin)
p = d["platforms"]["linux-x86_64"]
print(d["version"].lstrip("v"), p["url"], p.get("content_length", "0"))') || fail "The update list cannot be parsed"
set -- $parsed
VER=$1 URL=$2 SIZE=$3
case "$URL" in
  https://files.grass.io/file/grass-extension-upgrades/*.deb) ;;
  *) fail "Unexpected download address: $URL" ;;
esac
CUR=$(cat "$VERFILE" 2>/dev/null || true)
if [ "$CUR" = "$VER" ] && [ -x /usr/bin/grass-desktop ]; then echo "Grass $VER is up to date."; exit 0; fi
echo "Grass installation: ${CUR:-nincs} -> $VER"
TMP=$(mktemp -d)
curl -fsSL --max-time 300 -o "$TMP/grass.deb" "$URL" || fail "download failed"
GOT=$(stat -c %s "$TMP/grass.deb")
[ "$SIZE" = "0" ] || [ "$GOT" = "$SIZE" ] || fail "invalid size ($GOT, expected: $SIZE)"
[ "$(dpkg-deb -f "$TMP/grass.deb" Package 2>/dev/null)" = "grass-desktop" ] || fail "not Grass package"
dpkg-deb -x "$TMP/grass.deb" "$TMP/root" || fail "the package cannot be unpacked"
[ -x "$TMP/root/usr/bin/grass-desktop" ] || fail "the grass-desktop program is not included in the package"
if ldd "$TMP/root/usr/bin/grass-desktop" | grep -q "not found"; then
  fail "The new version requires a missing system library: $(ldd "$TMP/root/usr/bin/grass-desktop" | grep 'not found' | head -3 | tr -s ' \n\t' ' ')"
fi
cp -a "$TMP/root/usr/." /usr/ || fail "file copy failed"
echo "$VER" > "$VERFILE"
rm -rf "$TMP"
echo "Grass $VER installed."
