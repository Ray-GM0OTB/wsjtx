#!/bin/bash
# QO-100 RX / QO-100 SSB setup: Python environment (PlutoSDR libraries,
# numpy/scipy, audio, Tk, serial) and the two apps, installed into
# /Applications.   Usage:  bash setup.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ENV=qo100rx
step () { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
die  () { printf '\n\033[1;31mERROR: %s\033[0m\n' "$*"; exit 1; }

CONDA=""
for c in "$HOME/miniforge3/bin/conda" "$HOME/mambaforge/bin/conda" "$HOME/miniconda3/bin/conda" \
         /opt/homebrew/Caskroom/miniforge/base/bin/conda /usr/local/Caskroom/miniforge/base/bin/conda \
         /opt/homebrew/bin/conda /usr/local/bin/conda "$(command -v conda || true)"; do
  [ -n "$c" ] && [ -x "$c" ] && { CONDA="$c"; break; }
done
[ -n "$CONDA" ] || die "conda not found. Install Miniforge: https://github.com/conda-forge/miniforge"
BASE="$("$CONDA" info --base)"
PY="$BASE/envs/$ENV/bin/python"
PKGS="python=3.12 numpy scipy pyadi-iio pylibiio libiio python-sounddevice tk pyserial"

step "Python environment '$ENV' (conda-forge: pyadi-iio, libiio, numpy, scipy, sounddevice, tk, pyserial)"
if [ -x "$PY" ] && "$PY" -c "import adi, iio, sounddevice, scipy, tkinter, serial" 2>/dev/null; then
  echo "already set up"
elif [ -x "$PY" ]; then
  "$CONDA" install -y -n "$ENV" -c conda-forge $PKGS
else
  "$CONDA" create -y -n "$ENV" -c conda-forge $PKGS
fi
"$PY" -c "import adi, iio, sounddevice, scipy, tkinter, serial; print('libraries OK, libiio', iio.version)" \
  || die "the environment is missing a library (see above)"

step "Checking for BlackHole 2ch (needed by QO-100 RX for WSJT-X)"
if "$PY" -c "import sounddevice as sd, sys; sys.exit(0 if any('BlackHole' in d['name'] for d in sd.query_devices()) else 1)"; then
  echo "OK"
else
  echo "BlackHole 2ch is not installed. Install it (asks for your password), then restart the Mac:"
  echo "    brew install blackhole-2ch"
fi

# build_app "App Name" python-module icon-file bundle-id
build_app() {
  local NAME="$1" MOD="$2" ICON="$3" BID="$4"
  local APP="$HERE/$NAME.app"
  rm -rf "$APP"
  mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
  cp -R "$HERE/qo100rx" "$HERE/tests" "$APP/Contents/Resources/"
  if [ "$MOD" = qo100ssb ]; then cp -R "$HERE/qo100ssb" "$APP/Contents/Resources/"; fi
  cp "$HERE/packaging/$ICON" "$APP/Contents/Resources/AppIcon.icns"
  find "$APP" -name __pycache__ -prune -exec rm -rf {} +
  {
    echo '#!/bin/bash'
    echo 'RES="$(cd "$(dirname "$0")/../Resources" && pwd)"'
    echo "LOG=\"\$HOME/Library/Logs/$NAME.log\""
    echo 'export PYTHONPATH="$RES"'
    echo "exec \"$PY\" -m $MOD \"\$@\" >>\"\$LOG\" 2>&1"
  } > "$APP/Contents/MacOS/$NAME"
  chmod +x "$APP/Contents/MacOS/$NAME"
  sed -e "s|@NAME@|$NAME|g" -e "s|@BID@|$BID|g" > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>@NAME@</string>
  <key>CFBundleDisplayName</key><string>@NAME@</string>
  <key>CFBundleIdentifier</key><string>@BID@</string>
  <key>CFBundleVersion</key><string>0.5.2</string>
  <key>CFBundleShortVersionString</key><string>0.5.2</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>@NAME@</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSLocalNetworkUsageDescription</key><string>@NAME@ talks to the PlutoSDR at 192.168.2.1.</string>
</dict>
</plist>
PLIST
  codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true
}

install_app() {
  local NAME="$1" MOD="$2"
  if pgrep -f "python.* -m $MOD( |$)" >/dev/null 2>&1; then
    echo "$NAME is running: quit it and run this script again to update /Applications"
  else
    rm -rf "/Applications/$NAME.app"
    ditto "$HERE/$NAME.app" "/Applications/$NAME.app"
    touch "/Applications/$NAME.app"              # refresh the Finder/Dock icon
    echo "$NAME: installed"
  fi
}

step "Building QO-100 RX.app (FT8 with WSJT-X) and QO-100 SSB.app (SSB voice, IC-9700)"
build_app "QO-100 RX" qo100rx AppIcon.icns uk.gm0otb.qo100rx
build_app "QO-100 SSB" qo100ssb AppIconSSB.icns uk.gm0otb.qo100ssb
echo "built"

step "Quick self-tests with simulated signals (no Pluto needed)"
PYTHONPATH="$HERE" "$PY" -m qo100rx --sim --nogui --no-audio --seconds 4 | tail -1
PYTHONPATH="$HERE" "$PY" -m qo100ssb --selftest "${TMPDIR:-/tmp}/qo100ssb-selftest.txt" || true
cat "${TMPDIR:-/tmp}/qo100ssb-selftest.txt" 2>/dev/null || true

step "Installing into /Applications"
install_app "QO-100 RX" qo100rx
install_app "QO-100 SSB" qo100ssb

printf '\n\033[1;32mDone.\033[0m  Start them from Applications or Launchpad: QO-100 RX (FT8) and QO-100 SSB (voice).\n'
echo "Logs: ~/Library/Logs/QO-100 RX.log and ~/Library/Logs/QO-100 SSB.log"
