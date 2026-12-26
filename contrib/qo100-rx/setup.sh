#!/bin/bash
# QO-100 RX setup: Python environment (PlutoSDR libraries, numpy/scipy, audio, Tk)
# and "QO-100 RX.app" in this folder.   Usage:  bash setup.sh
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

step "Python environment '$ENV' (conda-forge: pyadi-iio, libiio, numpy, scipy, sounddevice, tk)"
if [ -x "$PY" ] && "$PY" -c "import adi, iio, sounddevice, scipy, tkinter" 2>/dev/null; then
  echo "already set up"
elif [ -x "$PY" ]; then
  "$CONDA" install -y -n "$ENV" -c conda-forge python=3.12 numpy scipy pyadi-iio pylibiio libiio python-sounddevice tk
else
  "$CONDA" create -y -n "$ENV" -c conda-forge python=3.12 numpy scipy pyadi-iio pylibiio libiio python-sounddevice tk
fi
"$PY" -c "import adi, iio, sounddevice, scipy, tkinter; print('libraries OK, libiio', iio.version)" \
  || die "the environment is missing a library (see above)"

step "Checking for BlackHole 2ch"
if "$PY" -c "import sounddevice as sd, sys; sys.exit(0 if any('BlackHole' in d['name'] for d in sd.query_devices()) else 1)"; then
  echo "OK"
else
  echo "BlackHole 2ch is not installed. Install it (asks for your password), then restart the Mac:"
  echo "    brew install blackhole-2ch"
fi

step "Building QO-100 RX.app"
APP="$HERE/QO-100 RX.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp -R "$HERE/qo100rx" "$HERE/tests" "$APP/Contents/Resources/"
cp "$HERE/packaging/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
find "$APP" -name __pycache__ -prune -exec rm -rf {} +
cat > "$APP/Contents/MacOS/QO-100 RX" <<EOF
#!/bin/bash
RES="\$(cd "\$(dirname "\$0")/../Resources" && pwd)"
LOG="\$HOME/Library/Logs/QO-100 RX.log"
export PYTHONPATH="\$RES"
exec "$PY" -m qo100rx "\$@" >>"\$LOG" 2>&1
EOF
chmod +x "$APP/Contents/MacOS/QO-100 RX"
cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>QO-100 RX</string>
  <key>CFBundleDisplayName</key><string>QO-100 RX</string>
  <key>CFBundleIdentifier</key><string>uk.gm0otb.qo100rx</string>
  <key>CFBundleVersion</key><string>0.1.0</string>
  <key>CFBundleShortVersionString</key><string>0.1.0</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>QO-100 RX</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.utilities</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSLocalNetworkUsageDescription</key><string>QO-100 RX talks to the PlutoSDR at 192.168.2.1.</string>
</dict>
</plist>
EOF
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || true

step "Quick self-test with simulated signals (no Pluto needed)"
PYTHONPATH="$HERE" "$PY" -m qo100rx --sim --nogui --no-audio --seconds 4 | tail -2

step "Installing into /Applications"
if pgrep -f "python.* -m qo100rx" >/dev/null 2>&1; then
  echo "QO-100 RX is running: quit it and run this script again to update /Applications"
  DEST="$APP"
else
  rm -rf "/Applications/QO-100 RX.app"
  ditto "$APP" "/Applications/QO-100 RX.app"
  touch "/Applications/QO-100 RX.app"           # refresh the Finder/Dock icon
  DEST="/Applications/QO-100 RX.app"
  echo "OK"
fi

printf '\n\033[1;32mDone.\033[0m  Start it with:  open "%s"\n' "$DEST"
echo "Log file: ~/Library/Logs/QO-100 RX.log"
