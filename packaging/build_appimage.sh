#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -s):$(uname -m)" == Linux:x86_64 ]]
tool="${1:?Pass the verified appimagetool-x86_64.AppImage path}"
[[ -x "$tool" ]]
input=dist/TrustLedger
[[ -x "$input/TrustLedger" ]]
appdir=build/TrustLedger.AppDir
mkdir -p "$appdir/usr/lib" previews
cp -a "$input" "$appdir/usr/lib/trustledger"
cat > "$appdir/AppRun" <<'APP_RUN'
#!/bin/sh
set -eu
base="$(dirname "$(readlink -f "$0")")"
exec "$base/usr/lib/trustledger/TrustLedger" "$@"
APP_RUN
chmod +x "$appdir/AppRun"
cat > "$appdir/TrustLedger.desktop" <<'DESKTOP'
[Desktop Entry]
Name=TrustLedger
Type=Application
Exec=TrustLedger
Icon=trustledger
Categories=Office;
Terminal=false
DESKTOP
"${PYTHON:-python}" - "$appdir/trustledger.png" <<'PY'
import sys
from PIL import Image, ImageDraw
icon = Image.new("RGBA", (128, 128), (19, 57, 83, 255))
draw = ImageDraw.Draw(icon)
draw.rectangle((34, 24, 94, 104), outline="white", width=6)
for y in (47, 64, 81):
    draw.line((45, y, 83, y), fill="white", width=4)
icon.save(sys.argv[1])
PY
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$tool" --no-appstream "$appdir" previews/TrustLedger-1.0.0-RC2-linux-x86_64.AppImage

