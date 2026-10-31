# WSJT-X 3.0.2 with QRZ.com Logbook upload

This branch adds automatic upload of logged contacts to a
[QRZ.com Logbook](https://logbook.qrz.com/) to WSJT-X 3.0.2.

## What it adds

- **Settings → Reporting → QRZ.com Logbook**
  - *Upload logged contacts to QRZ.com Logbook* checkbox
  - *API key* field (hidden unless editing)
  - *Test* button – checks the key with QRZ (`ACTION=STATUS`)
- When enabled, every QSO accepted in the Log QSO dialog is sent to
  `https://logbook.qrz.com/api` with `ACTION=INSERT` as ADIF, in the
  background. The result (uploaded, duplicate, bad key, …) is shown in the
  status bar, so operating is never interrupted.
- Duplicates are not overwritten (`OPTION=REPLACE` is deliberately not used,
  because QRZ warns it can overwrite confirmed QSOs).

Your API key is on qrz.com under **My Logbook → Settings → API**. It also
selects which logbook receives the contacts. QRZ requires a subscription that
includes Logbook API access for `INSERT`.

The key is stored in `WSJT-X.ini` like other WSJT-X settings
(`QRZLogbookAPIKey`, `UploadToQRZLogbook`).

## Files changed

| File | Change |
|---|---|
| `Network/QRZLogbook.hpp/.cpp` | New uploader class (QNetworkAccessManager POST, response parsing) |
| `Configuration.hpp/.cpp/.ui` | New settings, persistence, UI group and Test button |
| `widgets/mainwindow.h/.cpp` | Upload on QSO accept; status-bar reporting |
| `CMakeLists.txt` | Builds `Network/QRZLogbook.cpp` |

## Building a macOS installer (Apple Silicon, macOS 27+)

`make-wsjtx-qrz-installer.sh` builds the official WSJT-X v3.0.2 with this
change using Homebrew (Qt 5, Hamlib, FFTW, Boost, gcc/gfortran) and produces a
self-contained `WSJT-X-3.0.2-QRZ.dmg`:

```
bash contrib/macos-qrz/make-wsjtx-qrz-installer.sh
```

It needs the Xcode Command Line Tools and Homebrew. Build notes for this
toolchain (gfortran 16, current Apple clang, Homebrew):

- configured as a GA release (`-DWSJT_RELEASE_CHANNEL=GA`); source builds
  default to `-devel`, which triggers WSJT-X's pre-release expiry
- MAP65 is skipped (`-DWSJT_SKIP_MAP65=ON`); it does not build with GCC 15+
- `-Wno-vla-cxx-extension` is added, since Apple clang now flags existing
  variable-length arrays and the build uses `-Werror`
- after `macdeployqt`, libraries it misses that are loaded via `@rpath`
  (e.g. `libbrotlicommon`, `libsharpyuv`) are copied into the bundle;
  without this the Qt `cocoa` plugin fails to load
- the result is ad-hoc signed: on first launch, right-click → Open

WSJT-X is © K1JT et al. and licensed under the GNU GPL v3; this change is
released under the same licence.
