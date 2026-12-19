"""WSJT-X waterfall palettes: same files, same 256-colour interpolation,
and the palette WSJT-X is currently set to."""
from __future__ import annotations

import os
import re
import sys

import numpy as np

HERE = os.path.join(os.path.dirname(__file__), "palettes")
POINTS = 256


def available():
    try:
        return sorted(f[:-4] for f in os.listdir(HERE) if f.endswith(".pal"))
    except OSError:
        return []


def read_pal(name: str):
    pts = []
    with open(os.path.join(HERE, name + ".pal")) as f:
        for line in f:
            parts = [p.strip() for p in line.strip().split(";")]
            if len(parts) == 3 and all(p.isdigit() for p in parts):
                pts.append(tuple(min(255, int(p)) for p in parts))
    return pts


def interpolate(points) -> np.ndarray:
    """WFPalette::interpolate from WSJT-X: 256 colours, linear between points."""
    pts = np.asarray(points, dtype=np.float64) / 255.0
    if len(pts) < 2:
        pts = np.vstack([pts, pts]) if len(pts) else np.array([[0, 0, 0], [1, 1, 1]], float)
    interval = POINTS / (len(pts) - 1)
    out = np.zeros((POINTS, 3))
    for i in range(POINTS):
        prior = int(i / interval)
        if prior >= len(pts) - 1:
            prior -= 1
        nxt = min(prior + 1, len(pts) - 1)
        inc = i - interval * prior
        out[i] = pts[prior] + inc * (pts[nxt] - pts[prior]) / interval
    return np.clip(np.round(out * 255), 0, 255).astype(np.uint8)


def wsjtx_ini_path():
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Preferences/WSJT-X.ini")
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", ""), "WSJT-X", "WSJT-X.ini")
    return os.path.expanduser("~/.config/WSJT-X.ini")


def wsjtx_palette_name(default="Default") -> str:
    """The palette chosen in WSJT-X (Wide Graph > Palette), if it is one of the files."""
    try:
        with open(wsjtx_ini_path(), encoding="utf-8", errors="replace") as f:
            text = f.read()
        m = re.search(r"^\[WideGraph\][^\[]*?^WaterfallPalette=(.+)$", text, re.M | re.S)
        name = m.group(1).strip() if m else default
    except OSError:
        name = default
    return name if name in available() else default


def wsjtx_colours() -> tuple[str, np.ndarray]:
    name = wsjtx_palette_name()
    try:
        return name, interpolate(read_pal(name))
    except OSError:
        return "Default", interpolate([(0, 0, 0), (0, 6, 136), (0, 19, 198), (0, 32, 239), (172, 167, 105),
                                       (194, 198, 49), (225, 228, 107), (255, 255, 0), (255, 51, 0)])
