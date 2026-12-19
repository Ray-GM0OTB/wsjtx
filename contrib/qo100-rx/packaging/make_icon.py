"""QO-100 RX app icon: a dish aimed at a geostationary satellite above an FT8 waterfall.
Draws every macOS icon size as vector art, then packs them into an .icns file."""
import io
import math
import struct
import sys

import cairocffi as cairo

OUT = sys.argv[1] if len(sys.argv) > 1 else "."


def rounded_rect(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def draw(size):
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    cr = cairo.Context(surf)
    cr.scale(size / 1024, size / 1024)
    small = size <= 32
    # macOS icon grid: 824 px tile, 100 px margin, soft shadow
    X, Y, W, R = 100, 92, 824, 186
    if not small:
        for i in range(12):
            cr.set_source_rgba(0, 0, 0, 0.018)
            rounded_rect(cr, X - i * 0.5, Y + 14 + i * 1.2, W + i, W, R)
            cr.fill()
    rounded_rect(cr, X, Y, W, W, R)
    cr.save()
    cr.clip()
    g = cairo.LinearGradient(0, Y, 0, Y + W)
    g.add_color_stop_rgb(0.0, 0.05, 0.09, 0.22)
    g.add_color_stop_rgb(0.62, 0.09, 0.16, 0.38)
    g.add_color_stop_rgb(1.0, 0.03, 0.06, 0.16)
    cr.set_source(g)
    cr.paint()

    # stars
    if not small:
        import random
        rnd = random.Random(7)
        for _ in range(26):
            sx, sy = X + rnd.random() * W, Y + 40 + rnd.random() * 360
            cr.set_source_rgba(1, 1, 1, 0.25 + 0.5 * rnd.random())
            cr.arc(sx, sy, 1.6 + 2.2 * rnd.random(), 0, 2 * math.pi)
            cr.fill()

    # waterfall band at the bottom with FT8-style traces
    wy = Y + W * 0.70
    wg = cairo.LinearGradient(0, wy, 0, Y + W)
    wg.add_color_stop_rgb(0, 0.02, 0.10, 0.20)
    wg.add_color_stop_rgb(1, 0.01, 0.04, 0.10)
    cr.set_source(wg)
    cr.rectangle(X, wy, W, Y + W - wy)
    cr.fill()
    cr.set_source_rgba(0.35, 0.85, 1.0, 0.55)
    cr.set_line_width(3)
    cr.move_to(X, wy)
    cr.line_to(X + W, wy)
    cr.stroke()
    traces = [(0.17, 0.9), (0.29, 0.6), (0.44, 1.0), (0.58, 0.7), (0.71, 0.95), (0.84, 0.55)]
    for fx, a in (traces if not small else traces[::2]):
        x0 = X + W * fx
        tg = cairo.LinearGradient(0, wy, 0, Y + W)
        tg.add_color_stop_rgba(0, 1.0, 0.85, 0.25, a)
        tg.add_color_stop_rgba(1, 1.0, 0.45, 0.10, a * 0.25)
        cr.set_source(tg)
        cr.rectangle(x0, wy + 10, 26 if not small else 40, Y + W - wy)
        cr.fill()

    # satellite, upper right
    sx, sy = X + W * 0.76, Y + W * 0.22
    cr.save()
    cr.translate(sx, sy)
    cr.scale(0.78, 0.78)
    cr.rotate(-0.42)
    cr.set_source_rgb(0.30, 0.55, 0.95)
    for side in (-1, 1):                       # solar panels
        cr.rectangle(side * 40 + (0 if side > 0 else -118), -30, 118, 60)
        cr.fill()
    cr.set_source_rgba(0.75, 0.88, 1.0, 0.7)
    cr.set_line_width(3)
    for side in (-1, 1):
        base = side * 40 + (0 if side > 0 else -118)
        for k in range(1, 4):
            cr.move_to(base + k * 118 / 4, -30); cr.line_to(base + k * 118 / 4, 30)
        cr.stroke()
    cr.set_source_rgb(0.93, 0.80, 0.35)       # gold body
    rounded_rect(cr, -40, -44, 80, 88, 12)
    cr.fill()
    cr.set_source_rgb(0.98, 0.98, 1.0)        # dish antenna on the body
    cr.arc(0, 54, 20, 0, math.pi)
    cr.fill()
    cr.restore()

    # dish, lower left, aimed at the satellite
    dx, dy = X + W * 0.31, Y + W * 0.53
    ang = math.atan2(sy - dy, sx - dx)
    # signal arcs from the satellite toward the dish
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    for k, alpha in ((0, 0.95), (1, 0.7), (2, 0.45)):
        r = 160 + k * 50
        cr.set_source_rgba(0.45, 0.95, 1.0, alpha)
        cr.set_line_width(20 if not small else 30)
        cr.arc(sx, sy, r, ang + math.pi - 0.30, ang + math.pi + 0.30)
        cr.stroke()
    # mount: a post from the back of the dish down to the ground line, with a foot
    rot = ang + math.pi / 2
    bx = dx + 20 * math.cos(rot) - 40 * math.sin(rot)
    by = dy + 20 * math.sin(rot) + 40 * math.cos(rot)
    cr.set_source_rgb(0.55, 0.61, 0.72)
    cr.set_line_width(28)
    cr.move_to(bx, by); cr.line_to(bx, wy - 6)
    cr.stroke()
    rounded_rect(cr, bx - 70, wy - 26, 140, 26, 8)
    cr.fill()
    cr.save()
    cr.translate(dx, dy)
    cr.rotate(rot)
    # reflector: a parabolic bowl opening toward the satellite
    dg = cairo.LinearGradient(-170, 0, 170, 0)
    dg.add_color_stop_rgb(0, 0.82, 0.86, 0.93)
    dg.add_color_stop_rgb(0.5, 1.0, 1.0, 1.0)
    dg.add_color_stop_rgb(1, 0.70, 0.76, 0.86)
    cr.set_source(dg)
    cr.move_to(-175, -40)
    cr.curve_to(-150, 75, 150, 75, 175, -40)
    cr.curve_to(110, 0, -110, 0, -175, -40)
    cr.close_path()
    cr.fill()
    # feed arm and LNB at the focus
    cr.set_source_rgb(0.85, 0.88, 0.95)
    cr.set_line_width(12)
    cr.move_to(0, 30); cr.line_to(0, -120)
    cr.stroke()
    cr.set_source_rgb(0.98, 0.55, 0.20)
    rounded_rect(cr, -22, -165, 44, 56, 10)
    cr.fill()
    cr.restore()

    cr.restore()
    # thin highlight rim
    if not small:
        rounded_rect(cr, X + 1.5, Y + 1.5, W - 3, W - 3, R)
        cr.set_source_rgba(1, 1, 1, 0.10)
        cr.set_line_width(3)
        cr.stroke()
    buf = io.BytesIO()
    surf.write_to_png(buf)
    return buf.getvalue()


# icns: PNG payloads for each type
TYPES = [("icp4", 16), ("icp5", 32), ("icp6", 64), ("ic07", 128), ("ic08", 256),
         ("ic09", 512), ("ic10", 1024), ("ic11", 32), ("ic12", 64), ("ic13", 256), ("ic14", 512)]
pngs = {}
for _, s in TYPES:
    if s not in pngs:
        pngs[s] = draw(s)
body = b"".join(t.encode() + struct.pack(">I", 8 + len(pngs[s])) + pngs[s] for t, s in TYPES)
with open(f"{OUT}/AppIcon.icns", "wb") as f:
    f.write(b"icns" + struct.pack(">I", 8 + len(body)) + body)
for s in (1024, 256, 64, 32, 16):
    with open(f"{OUT}/icon_{s}.png", "wb") as f:
        f.write(pngs[s])
print("wrote AppIcon.icns and PNGs")
