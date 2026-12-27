"""Draws the built-in backgrounds: python3 tools/make_backgrounds.py phone_studio/backgrounds (needs Pillow and numpy)"""
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

W, H = 1920, 1080
out = Path(sys.argv[1])
out.mkdir(exist_ok=True)
yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
rng = np.random.default_rng(4)
random.seed(4)


def rgb(h):
    return np.array([int(h[i:i + 2], 16) for i in (1, 3, 5)], np.float32)


def gradient(top, bottom, glow=None, at=(.5, .5), r=.6):
    t = (.75 * yy / H + .25 * xx / W)[..., None]
    a = rgb(top) * (1 - t) + rgb(bottom) * t
    if glow:
        d = np.exp(-(((xx / W - at[0]) * 1.6) ** 2 + (yy / H - at[1]) ** 2) / r ** 2)[..., None]
        a = a * (1 - .7 * d) + rgb(glow) * .7 * d
    return a


def save(name, a):
    a = np.asarray(a, np.float32) + rng.normal(0, 1.6, (H, W, 1))  # a little grain, so smooth areas show no stripes
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(out / f"{name}.jpg", quality=90)


def lights(img, spots, blur):
    """Add soft glowing lights: (x, y, radius, colour)."""
    glow = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(glow)
    for x, y, r, c in spots:
        d.ellipse([x - r, y - r, x + r, y + r], fill=c)
    wide = glow.filter(ImageFilter.GaussianBlur(blur * 9))
    return ImageChops.screen(ImageChops.screen(img, glow.filter(ImageFilter.GaussianBlur(blur))), wide)


def plant(d, x, y, size, colours):
    for i in range(16):
        a = np.pi * (1.08 + .84 * i / 15)
        n = size * random.uniform(.7, 1.1)
        tx, ty = x + np.cos(a) * n * .8, y + np.sin(a) * n
        mx, my, w = (x + tx) / 2, (y + ty) / 2, size * .11
        px, py = -np.sin(a) * w, np.cos(a) * w
        d.polygon([(x, y), (mx + px, my + py), (tx, ty), (mx - px, my - py)], fill=random.choice(colours))


save("1-ocean", gradient("#0b3a66", "#0a1a33", "#2aa7c9", (.72, .25)))
save("2-sunset", gradient("#ffb37a", "#7a3b8f", "#ffd9a0", (.28, .3)))
save("3-lavender", gradient("#cfd4ff", "#8f86d6", "#f3eaff", (.7, .3)))

# Studio: a dark wall with panels, one purple and one teal lamp, small lights
im = Image.fromarray(gradient("#1d1b2a", "#0d0c14").astype(np.uint8))
d = ImageDraw.Draw(im)
for i in range(13):
    x = i * 160 - 40
    d.rectangle([x, 0, x + 146, 860], fill=(34, 32, 48) if i % 2 else (29, 27, 42))
d.rectangle([0, 860, W, H], fill=(20, 18, 26))
a = np.asarray(im, np.float32)
for cx, cy, c, r in ((.12, .3, "#7c3aed", .55), (.92, .35, "#0891b2", .5)):
    a += rgb(c) * .75 * np.exp(-(((xx / W - cx) * 1.7) ** 2 + (yy / H - cy) ** 2) / r ** 2)[..., None]
im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(9))
save("4-studio", lights(im, [(250 + i * 74, 210 + int(26 * np.sin(i * .8)), 9, (255, 196, 120)) for i in range(20)], 5))

# Office: bright wall, a big window, a shelf and a plant
im = Image.fromarray(gradient("#e9e5de", "#cfc8bd").astype(np.uint8))
d = ImageDraw.Draw(im)
d.rectangle([120, 90, 860, 760], fill=(250, 250, 248))
sky = Image.fromarray(gradient("#bfe0f5", "#f4f8f6").astype(np.uint8)).resize((700, 630))
im.paste(sky, (140, 110))
for x, h, c in ((150, 250, "#9fb4c0"), (270, 340, "#8ea5b3"), (420, 210, "#a9bcc6"), (560, 390, "#93a9b6"), (700, 280, "#a3b6c1")):
    d.rectangle([x, 740 - h, x + 110, 740], fill=c)
for x in (370, 605):
    d.rectangle([x, 100, x + 14, 750], fill=(250, 250, 248))
d.rectangle([140, 400, 840, 412], fill=(250, 250, 248))
for y in (330, 590):
    d.rectangle([1120, y, 1800, y + 22], fill=(158, 118, 82))
    x = 1150
    while x < 1560:
        w, h = random.randint(20, 42), random.randint(120, 185)
        d.rectangle([x, y - h, x + w, y], fill=random.choice(["#33658a", "#86bbd8", "#f6ae2d", "#f26419", "#5b6c5d", "#e8e4da", "#94524a"]))
        x += w + 3
d.rounded_rectangle([1640, 250, 1730, 330], 12, fill="#f4f1ea")
plant(d, 1685, 255, 150, ["#3f7d58", "#5a9a6e", "#2f6246"])
d.rounded_rectangle([1590, 830, 1790, 1080], 20, fill="#d9d2c6")
plant(d, 1690, 840, 330, ["#3f7d58", "#5a9a6e", "#2f6246", "#77b28a"])
save("5-office", im.filter(ImageFilter.GaussianBlur(13)))

# Library: warm wooden shelves with a lamp
im = Image.new("RGB", (W, H), "#2a1c14")
d = ImageDraw.Draw(im)
for row in range(5):
    y = 200 + row * 220
    x = 0
    while x < W:
        w, h = random.randint(24, 58), random.randint(130, 184)
        c = random.choice(["#6b2d2a", "#7d5a3c", "#2f4a4f", "#8a6d3b", "#4a3a5c", "#a08a62", "#3d4f36", "#59302b"])
        d.rectangle([x, y - h, x + w, y], fill=c)
        d.rectangle([x + 5, y - h + 22, x + w - 5, y - h + 28], fill="#c9a866")
        x += w + random.choice([2, 3, 4, 26])
    d.rectangle([0, y, W, y + 26], fill="#5a3a24")
for x in (0, 630, 1270, W - 24):
    d.rectangle([x, 0, x + 26, H], fill="#4c301d")
a = np.asarray(im.filter(ImageFilter.GaussianBlur(11)), np.float32)
warm = np.exp(-(((xx / W - .82) * 1.5) ** 2 + (yy / H - .3) ** 2) / .5 ** 2)[..., None]
save("6-library", a * (.62 + .6 * warm) + rgb("#ffb35c") * .22 * warm)
