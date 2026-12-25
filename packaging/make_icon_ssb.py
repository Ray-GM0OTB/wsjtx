"""QO-100 SSB app icon: the QO-100 RX icon with an orange "SSB" badge.
Writes packaging/AppIconSSB.icns and qo100ssb/icon.png."""
import io
import math
import os
import struct
import sys

import cairocffi as cairo

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "make_icon.py")).read().split("# icns:")[0]
ns = {"__name__": "icon_base"}
sys.argv = [sys.argv[0], HERE]
exec(compile(src, "make_icon.py", "exec"), ns)


def draw(size):
    base = cairo.ImageSurface.create_from_png(io.BytesIO(ns["draw"](size)))
    cr = cairo.Context(base)
    cr.scale(size / 1024, size / 1024)
    x, y, w, h, r = 470, 610, 420, 230, 70
    cr.set_source_rgba(0, 0, 0, 0.35)
    ns["rounded_rect"](cr, x + 6, y + 10, w, h, r); cr.fill()
    g = cairo.LinearGradient(0, y, 0, y + h)
    g.add_color_stop_rgb(0, 1.0, 0.62, 0.15)
    g.add_color_stop_rgb(1, 0.90, 0.38, 0.05)
    cr.set_source(g)
    ns["rounded_rect"](cr, x, y, w, h, r); cr.fill()
    cr.set_source_rgb(1, 1, 1)
    cr.select_font_face("Helvetica", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(168)
    xb, yb, tw, th, _, _ = cr.text_extents("SSB")
    cr.move_to(x + (w - tw) / 2 - xb, y + (h - th) / 2 - yb)
    cr.show_text("SSB")
    buf = io.BytesIO()
    base.write_to_png(buf)
    return buf.getvalue()


TYPES = [("icp4", 16), ("icp5", 32), ("icp6", 64), ("ic07", 128), ("ic08", 256), ("ic09", 512),
         ("ic10", 1024), ("ic11", 32), ("ic12", 64), ("ic13", 256), ("ic14", 512)]
pngs = {}
for _, s in TYPES:
    if s not in pngs:
        pngs[s] = draw(s)
body = b"".join(t.encode() + struct.pack(">I", 8 + len(pngs[s])) + pngs[s] for t, s in TYPES)
with open(os.path.join(HERE, "AppIconSSB.icns"), "wb") as f:
    f.write(b"icns" + struct.pack(">I", 8 + len(body)) + body)
with open(os.path.join(HERE, "..", "qo100ssb", "icon.png"), "wb") as f:
    f.write(pngs[256])
print("wrote AppIconSSB.icns and qo100ssb/icon.png")
