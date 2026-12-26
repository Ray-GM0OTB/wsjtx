"""Smoothly scrolling waterfall on a Tk canvas.

Each new line is written into a photo image twice the waterfall's height, at
row r and r + height, and the image is moved so rows r .. r + height - 1
show. Adding a line costs two one-row writes and a move, whatever the
window size, so the waterfall can scroll at 40 lines a second without
redrawing the whole picture. A copy of the history is kept (as a ring) to
redraw after a resize or a retune.
"""
from __future__ import annotations

import base64
import tkinter as tk

import numpy as np


def _ppm(img: np.ndarray) -> bytes:
    h, w, _ = img.shape
    return b"P6 %d %d 255\n" % (w, h) + np.ascontiguousarray(img).tobytes()


class ScrollingWaterfall:
    def __init__(self, canvas: tk.Canvas, width: int, height: int):
        self.c = canvas
        self.w, self.h = max(int(width), 2), max(int(height), 2)
        self.hist = np.zeros((self.h, self.w, 3), np.uint8)   # ring, newest at self.hp
        self.hp = 0
        self.r = 0
        self._raw_ok = True
        self.photo = tk.PhotoImage(width=self.w, height=2 * self.h)
        self.item = canvas.create_image(0, 0, anchor="nw", image=self.photo)
        canvas.tag_lower(self.item)

    # ---- drawing -------------------------------------------------------------------
    def _put(self, img: np.ndarray, y: int):
        data = _ppm(img)
        if self._raw_ok:
            try:
                self.photo.tk.call(self.photo.name, "put", data, "-format", "ppm", "-to", 0, y)
                return
            except tk.TclError:
                self._raw_ok = False              # older Tk: PPM data only as base64
        self.photo.tk.call(self.photo.name, "put", base64.b64encode(data), "-format", "ppm", "-to", 0, y)

    def add(self, line: np.ndarray):
        """New line at the top (uint8 RGB, width self.w)."""
        if line.shape[0] != self.w:
            return
        self.hp = (self.hp - 1) % self.h
        self.hist[self.hp] = line
        self.r = (self.r - 1) % self.h
        row = line[None, :, :]
        self._put(row, self.r)
        self._put(row, self.r + self.h)
        self.c.coords(self.item, 0, -self.r)

    def ordered(self) -> np.ndarray:
        """History, newest line first."""
        return np.concatenate((self.hist[self.hp:], self.hist[:self.hp]))

    def repaint(self):
        img = self.ordered()
        self.r = 0
        self._put(img, 0)
        self._put(img, self.h)
        self.c.coords(self.item, 0, 0)

    # ---- size and shifts -----------------------------------------------------------
    def resize(self, width: int, height: int):
        """Frequency (across) is stretched to the new width; lines are kept or
        cut, so time keeps its scale and a taller window fills as lines come."""
        width, height = max(int(width), 2), max(int(height), 2)
        if (width, height) == (self.w, self.h):
            return
        old = self.ordered()
        cols = (np.arange(width) * old.shape[1] // width).clip(0, old.shape[1] - 1)
        new = np.zeros((height, width, 3), np.uint8)
        n = min(height, old.shape[0])
        new[:n] = old[:n][:, cols]
        self.w, self.h = width, height
        self.hist, self.hp = new, 0
        self.photo = tk.PhotoImage(width=width, height=2 * height)
        self.c.itemconfigure(self.item, image=self.photo)
        self.repaint()

    def shift(self, px: int, fill=24):
        """Slide the history sideways (retuned: old signals stay at their frequency)."""
        if px == 0:
            return
        img = np.roll(self.ordered(), px, axis=1)
        if px > 0:
            img[:, :px] = fill
        else:
            img[:, px:] = fill
        self.hist, self.hp = img, 0
        self.repaint()
