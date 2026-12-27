"""Small pieces of the window: waveform, and thumbnails for the library."""
import hashlib
import subprocess
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk  # noqa: E402

CACHE = Path(GLib.get_user_cache_dir()) / "phone-studio"
pool = ThreadPoolExecutor(2)


class Wave(Gtk.Widget):
    """Scrolling sound bars, newest on the right."""

    def __init__(self, width, height, color="#ff453a", bar=3, gap=3):
        super().__init__(width_request=width, height_request=height, valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, overflow=Gtk.Overflow.HIDDEN)
        self.color, self.idle = Gdk.RGBA(), Gdk.RGBA()
        self.color.parse(color)
        self.idle.parse("rgba(255,255,255,.28)")
        self.bar, self.step = bar, bar + gap
        self.levels = deque([0.0] * 400, maxlen=400)
        self.set_tooltip_text("Microphone level")

    def push(self, v):
        self.levels.append(v)
        self.queue_draw()

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        n = min(len(self.levels), w // self.step)
        for i, v in enumerate(list(self.levels)[-n:] if n else []):
            bh = max(self.bar, v * h)
            r = Graphene.Rect().init(w - (n - i) * self.step, (h - bh) / 2, self.bar, bh)
            rounded = Gsk.RoundedRect()
            rounded.init_from_rect(r, self.bar / 2)
            snap.push_rounded_clip(rounded)
            snap.append_color(self.color if v > .02 else self.idle, r)
            snap.pop()


def length(sec):
    s = round(sec)
    return f"{s // 3600}:{s // 60 % 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def describe(path):
    """(thumbnail path or None, length text) for a file. Slow the first time, then cached."""
    CACHE.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{path}{path.stat().st_mtime_ns}".encode()).hexdigest()
    jpg, txt = CACHE / f"{key}.jpg", CACHE / f"{key}.txt"
    if not txt.exists():
        moving = path.suffix.lower() in (".mp4", ".mkv", ".mov", ".m4a")
        secs = 0.0
        if moving:
            p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
            try:
                secs = float(p.stdout)
            except ValueError:
                pass
        if path.suffix.lower() != ".m4a":
            subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *(["-ss", str(min(1, secs / 2))] if secs else []), "-i", str(path), "-frames:v", "1",
                            "-vf", "scale=480:270:force_original_aspect_ratio=increase,crop=480:270", str(jpg)], capture_output=True)
        txt.write_text(length(secs) if secs else "")
    return (jpg if jpg.exists() else None), txt.read_text()
