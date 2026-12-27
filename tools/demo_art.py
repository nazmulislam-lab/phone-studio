"""Draws the made-up presenter and slide used in the pictures of the README: python3 tools/demo_art.py OUTDIR"""
import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H, K, FPS, SECONDS = 1280, 720, 2, 30, 8
FONT = "/usr/share/fonts/opentype/inter/Inter-%s.otf"


def font(size, weight="Bold"):
    return ImageFont.truetype(FONT % weight, size)


def room():
    im = Image.new("RGB", (W * K, H * K))
    d = ImageDraw.Draw(im)
    for y in range(H * K):
        t = y / (H * K)
        d.line([(0, y), (W * K, y)], fill=(int(38 + 30 * t), int(52 + 30 * t), int(86 + 34 * t)))
    glow = Image.new("RGB", im.size)
    ImageDraw.Draw(glow).ellipse([s * K for s in (840, -60, 1300, 400)], fill=(150, 92, 40))
    glow = glow.resize((W // 4, H // 4)).filter(ImageFilter.GaussianBlur(32)).resize(im.size)
    im = Image.composite(Image.blend(im, Image.new("RGB", im.size, (255, 178, 96)), .55), im, glow.convert("L"))
    d = ImageDraw.Draw(im)

    def box(x, y, w, h, c, r=0):
        d.rounded_rectangle([x * K, y * K, (x + w) * K, (y + h) * K], r * K, fill=c)
    box(70, 210, 300, 12, (120, 84, 60), 4)
    for x, w, h, c in ((90, 26, 96, "#ff6b6b"), (120, 22, 80, "#ffd166"), (146, 30, 104, "#4ecdc4"), (180, 20, 88, "#f7f7f7"), (204, 28, 98, "#a78bfa")):
        box(x, 210 - h, w, h, c, 3)
    box(292, 168, 46, 42, "#e07a5f", 8)
    for a in (-50, -25, 0, 25, 50):
        x2, y2 = 315 + 60 * math.sin(math.radians(a)), 168 - 66 * math.cos(math.radians(a))
        d.line([315 * K, 168 * K, x2 * K, y2 * K], fill="#5cb85c", width=9 * K)
    box(70, 400, 220, 12, (120, 84, 60), 4)
    box(100, 330, 90, 70, "#f2e9de", 6)
    box(110, 340, 70, 50, "#3d5a80", 3)
    box(1070, 200, 10, 400, "#2b2b33")
    d.polygon([v * K for v in (1010, 210, 1140, 210, 1112, 110, 1038, 110)], fill="#ffdca8")
    return im


def person(im, t):
    d = ImageDraw.Draw(im)
    bob, sway = 5 * math.sin(2 * math.pi * t / 2), 7 * math.sin(2 * math.pi * t / 4)
    skin, dark, shirt = "#e9b48f", "#d99f79", "#ff7a59"
    cx, cy = 640 + sway, 300 + bob

    def ell(x, y, rx, ry, c):
        d.ellipse([(x - rx) * K, (y - ry) * K, (x + rx) * K, (y + ry) * K], fill=c)
    d.rounded_rectangle([400 * K, (520 + bob * .4) * K, 880 * K, 900 * K], 130 * K, fill=shirt)
    d.rounded_rectangle([(cx - 44) * K, 400 * K, (cx + 44) * K, 560 * K], 40 * K, fill=dark)
    ell(cx, cy - 26, 150, 158, "#3b2a26")
    ell(cx - 128, cy + 14, 22, 32, skin)
    ell(cx + 128, cy + 14, 22, 32, skin)
    d.rounded_rectangle([(cx - 124) * K, (cy - 100) * K, (cx + 124) * K, (cy + 150) * K], 118 * K, fill=skin)
    d.pieslice([(cx - 134) * K, (cy - 176) * K, (cx + 134) * K, (cy + 40) * K], 180, 360, fill="#3b2a26")
    blink = (t % 4) > 3.85
    for s in (-1, 1):
        ex = cx + s * 50
        if blink:
            d.line([(ex - 14) * K, (cy + 12) * K, (ex + 14) * K, (cy + 12) * K], fill="#3b2a26", width=5 * K)
        else:
            ell(ex, cy + 12, 12, 15, "#2a1d1a")
            ell(ex + 4, cy + 7, 4, 4, "white")
        d.arc([(ex - 24) * K, (cy - 28) * K, (ex + 24) * K, (cy + 4) * K], 205, 335, fill="#3b2a26", width=6 * K)
        ell(cx + s * 78, cy + 58, 20, 12, "#eb9c80")
    talk = 6 + 13 * abs(math.sin(2 * math.pi * t * 1.75)) * (1 if (t % 4) < 3 else .25)
    ell(cx, cy + 88, 32, talk, "#7a2e2e")
    d.rectangle([(cx - 22) * K, (cy + 88 - talk * .8) * K, (cx + 22) * K, (cy + 88 - talk * .3) * K], fill="white")
    lift = 26 * math.sin(2 * math.pi * t / 2)
    hx, hy = 905 + lift * .3, 500 - lift
    d.line([850 * K, 720 * K, hx * K, (hy + 40) * K], fill=shirt, width=86 * K)
    ell(hx, hy, 44, 46, skin)
    for i in range(4):
        d.line([(hx - 27 + i * 18) * K, (hy - 10) * K, (hx - 34 + i * 23) * K, (hy - 72 + abs(i - 1.5) * 9) * K], fill=skin, width=17 * K)
        ell(hx - 34 + i * 23, hy - 72 + abs(i - 1.5) * 9, 8.5, 8.5, skin)


def slide(path):
    im = Image.new("RGB", (1920, 1080), "#f7f7f8")
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([140, 130, 320, 182], 26, fill="#0a84ff")
    d.text((230, 156), "LESSON 1", font=font(26), fill="white", anchor="mm")
    d.text((140, 220), "What is a coding agent?", font=font(96), fill="#1c1c1e")
    for i, (c, a, b) in enumerate((("#5e5ce6", "It reads", "your files"), ("#ff9f0a", "It changes", "what you ask for"), ("#30d158", "It checks", "its own work"))):
        x = 140 + i * 430
        d.rounded_rectangle([x, 370, x + 400, 640], 32, fill="white", outline="#e3e3e8", width=3)
        d.ellipse([x + 36, 402, x + 108, 474], fill=c)
        d.text((x + 72, 438), str(i + 1), font=font(38), fill="white", anchor="mm")
        d.text((x + 36, 500), a, font=font(44), fill="#1c1c1e")
        d.text((x + 36, 560), b, font=font(34, "Regular"), fill="#6e6e73")
    im.save(path)


def main():
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    slide(out / "slide.png")
    base = room()
    ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
                           "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-g", "15", "-bf", "0", "-pix_fmt", "yuv420p", str(out / "presenter.mp4")], stdin=subprocess.PIPE)
    for i in range(FPS * SECONDS):
        im = base.copy()
        person(im, i / FPS)
        im = im.reduce(K)
        if i == 20:
            im.save(out / "presenter.png")
        ff.stdin.write(im.tobytes())
    ff.stdin.close()
    ff.wait()


if __name__ == "__main__":
    main()
