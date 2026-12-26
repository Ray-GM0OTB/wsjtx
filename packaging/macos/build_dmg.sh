#!/bin/bash
# Builds stand-alone QO-100 RX.app and QO-100 SSB.app (Python, PlutoSDR library,
# audio and serial libraries all inside) and a DMG for each.
#
# Run in a conda environment with: python 3.12, numpy, libiio, pylibiio,
# pyadi-iio, tk, pyserial (conda-forge) and pyinstaller, sounddevice (pip).
#   bash packaging/macos/build_dmg.sh            -> dist/*.dmg
set -euo pipefail
cd "$(dirname "$0")/../.."
VERSION="${VERSION:-0.3.0}"
ARCH="$(uname -m)"; [ "$ARCH" = arm64 ] && ARCHNAME=AppleSilicon || ARCHNAME=Intel
rm -rf build dist dmg && mkdir -p build dist dmg

# libiio for the Pluto, named so ctypes.util.find_library("iio") finds it
LIBIIO="$(python -c 'import os,sys; print(os.path.realpath(os.path.join(sys.prefix,"lib","libiio.dylib")))')"
test -f "$LIBIIO" || { echo "libiio not found in this environment"; exit 1; }
cp "$LIBIIO" build/libiio.dylib

build_app () {
  local NAME="$1" MOD="$2" ICON="$3" BID="$4"; shift 4
  pyinstaller --noconfirm --windowed --log-level WARN \
    --name "$NAME" --icon "$PWD/$ICON" --osx-bundle-identifier "$BID" \
    --add-data "$PWD/qo100rx/icon.png:qo100rx" --add-data "$PWD/qo100rx/palettes:qo100rx/palettes" \
    --add-binary "$PWD/build/libiio.dylib:." \
    --collect-submodules adi --hidden-import iio --collect-all sounddevice \
    --exclude-module scipy --exclude-module matplotlib --exclude-module IPython \
    --paths "$PWD" --distpath "$PWD/dist" --workpath "$PWD/build/$MOD" --specpath "$PWD/build" \
    "$@" "$PWD/packaging/macos/run_$MOD.py"
  local APP="dist/$NAME.app" PL="dist/$NAME.app/Contents/Info.plist"
  /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $VERSION" "$PL"
  /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $VERSION" "$PL" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $VERSION" "$PL"
  /usr/libexec/PlistBuddy -c "Add :NSLocalNetworkUsageDescription string '$NAME talks to the PlutoSDR on the network (192.168.2.1).'" "$PL"
  /usr/libexec/PlistBuddy -c "Add :LSApplicationCategoryType string public.app-category.utilities" "$PL"
  codesign --force --deep --sign - "$APP"
  echo "== self-test $NAME"
  "$APP/Contents/MacOS/$NAME" --selftest "build/$MOD-selftest.txt"
  cat "build/$MOD-selftest.txt"
  grep -q '^PASS' "build/$MOD-selftest.txt"
}

build_app "QO-100 RX" qo100rx packaging/AppIcon.icns uk.gm0otb.qo100rx
build_app "QO-100 SSB" qo100ssb packaging/AppIconSSB.icns uk.gm0otb.qo100ssb \
  --add-data "$PWD/qo100ssb/icon.png:qo100ssb" --hidden-import serial --hidden-import serial.tools.list_ports

make_dmg () {
  local NAME="$1" NOTE="$2"
  local DIR="dmg/$NAME" OUT="dist/${NAME// /-}-$VERSION-macOS-$ARCHNAME.dmg"
  mkdir -p "$DIR"
  cp -R "dist/$NAME.app" "$DIR/"
  ln -s /Applications "$DIR/Applications"
  printf '%s\n' "$NOTE" > "$DIR/READ ME.txt"
  hdiutil create -volname "$NAME" -srcfolder "$DIR" -ov -format UDZO -fs HFS+ "$OUT" >/dev/null
  echo "$OUT: $(du -h "$OUT" | cut -f1)"
}

make_dmg "QO-100 RX" "QO-100 RX $VERSION by GM0OTB: PlutoSDR receiver for FT8/FT4/Q65 on QO-100, for WSJT-X.

Install: drag QO-100 RX onto Applications. First start: if macOS says it can't
check the app, open System Settings > Privacy & Security and click Open Anyway.

Needs: BlackHole 2ch (brew install blackhole-2ch), set as WSJT-X's audio input.
Everything else (Python, PlutoSDR library) is inside the app.
Instructions: https://github.com/Ray-GM0OTB/qo100-rx"

make_dmg "QO-100 SSB" "QO-100 SSB $VERSION by GM0OTB: whole-transponder PlutoSDR receiver for SSB on
QO-100, with click-to-tune that also tunes your IC-9700 over CAT.

Install: drag QO-100 SSB onto Applications. First start: if macOS says it can't
check the app, open System Settings > Privacy & Security and click Open Anyway.

Run one Pluto app at a time, and close WSJT-X first (it uses the same IC-9700
CAT port). Everything (Python, PlutoSDR library, serial) is inside the app.
Instructions: https://github.com/Ray-GM0OTB/qo100-rx"

ls -la dist/*.dmg
