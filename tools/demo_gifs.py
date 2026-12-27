"""Turns the filmed tour into GIFs and pictures: python3 tools/demo_gifs.py FRAMESDIR DOCSDIR [hero]"""
import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

src, docs = Path(sys.argv[1]), Path(sys.argv[2])
FONT = ImageFont.truetype("/usr/share/fonts/opentype/inter/Inter-SemiBold.otf", 27)
PAD, FOOT, FPS = 24, 72, 10
GIFS = {"tour": None, "video": ("video", "photo"), "screen": ("screen", "screen2"), "tune": ("tune",)}
ARROW = [(0, 0), (0, 27), (6.5, 21.5), (11, 31.5), (16, 29.3), (11.6, 19.6), (20, 19.6)]


def window(f):
    im = Image.open(src / f"{f['n']:04}.raw").convert("RGBA")
    if "pop" in f:
        p = Image.open(src / f"{f['n']:04}p.raw").convert("RGBA")
        im.alpha_composite(p, (max(0, round(f["pop"][0])), max(0, round(f["pop"][1]))))
    return im


def finish(f):
    """One finished picture: backdrop, window, mouse pointer and a caption."""
    win = window(f)
    if f["still"]:
        win.save(docs / f"{f['still']}.png", optimize=True)
    d = ImageDraw.Draw(win)
    if f["down"]:
        ring = Image.new("RGBA", win.size)
        ImageDraw.Draw(ring).ellipse([f["x"] - 20, f["y"] - 20, f["x"] + 20, f["y"] + 20], fill=(10, 132, 255, 120))
        win.alpha_composite(ring)
    pts = [(f["x"] + x, f["y"] + y) for x, y in ARROW]
    d.polygon(pts, fill="black", outline="white", width=2)
    im = Image.new("RGB", (win.width + 2 * PAD, win.height + PAD + FOOT), "#26263a")
    im.paste(win, (PAD, PAD), win)
    ImageDraw.Draw(im).text((im.width / 2, win.height + PAD + FOOT / 2), f["text"], font=FONT, fill="white", anchor="mm")
    im.save(src / f"f{f['n']:04}.png", compress_level=1)
    return f["n"]


def gif(name, use, cover):
    # open on a good moment, because that is what people see while the page loads
    lines = [f"file 'f{cover['n']:04}.png'\nduration 0.8"] if cover else []
    for a, b in zip(use, use[1:] + [None]):
        gap = min(.25, max(.04, b["t"] - a["t"])) if b else 1.2
        lines.append(f"file 'f{a['n']:04}.png'\nduration {gap:.3f}")
    listing = src / f"{name}.txt"
    listing.write_text("\n".join(lines) + f"\nfile 'f{use[-1]['n']:04}.png'\n")
    width = 860 if name in ("tour", "hero") else 760
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-i", str(listing), "-vf",
                    f"fps={FPS},scale={width}:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=200:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle",
                    "-loop", "0", str(docs / f"{name}.gif")], check=True)
    return f"{name}.gif {(docs / f'{name}.gif').stat().st_size / 1e6:.1f} MB, {sum(min(.25, b['t'] - a['t']) for a, b in zip(use, use[1:])):.0f}s"


def main():
    frames = json.loads((src / "frames.json").read_text())
    with ProcessPoolExecutor(3) as pool:
        list(pool.map(finish, frames, chunksize=8))
        if "hero" in sys.argv:  # one short clip of a real person, without the moments when the camera restarts
            use = [f for f in frames if f["part"] == "pair" or not f["off"]]
            print(gif("hero", use, [f for f in use if f["part"] == "back"][-6]))
            return
        parts = [[f for f in frames if p is None or f["part"] in p] for p in GIFS.values()]
        shared = [f for f in frames if f["part"] == "screen"][-1]
        filmed = next(f for f in frames if f["still"] == "recording")
        for r in pool.map(gif, GIFS, parts, [shared, filmed, shared, None]):
            print(r)


if __name__ == "__main__":
    main()
