#!/usr/bin/env bash
# SPDX-License-Identifier: MPL-2.0
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -s):$(uname -m)" == Darwin:arm64 ]]
app=dist/TrustLedger.app
[[ "$(lipo -archs "$app/Contents/MacOS/TrustLedger")" == arm64 ]]
codesign --verify --deep --strict "$app"
image=previews/TrustLedger-1.0.0-RC2-macos-arm64.dmg
mkdir -p previews build/dmg-root build/dmg-mount
ditto "$app" build/dmg-root/TrustLedger.app
hdiutil create -srcfolder build/dmg-root -volname 'TrustLedger' -format UDZO "$image"
hdiutil verify "$image"
hdiutil attach -readonly -nobrowse -mountpoint "$PWD/build/dmg-mount" "$image"
trap 'hdiutil detach "$PWD/build/dmg-mount"' EXIT
codesign --verify --deep --strict build/dmg-mount/TrustLedger.app

