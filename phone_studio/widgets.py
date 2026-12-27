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


class FaceHandle(Gtk.Widget):
    """Lets the mouse drag the face box around on the live picture."""

    def __init__(self, get_box, moved, dropped):
        super().__init__(hexpand=True, vexpand=True)
        self.get_box, self.moved, self.dropped = get_box, moved, dropped
        self.held = self.over = False
        self.white = Gdk.RGBA()
        self.white.parse("#ffffff")
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._hover)
        motion.connect("leave", lambda *_: self._set_over(False))
        self.add_controller(motion)

    def view(self):
        """Where the 1920x1080 picture sits inside this widget: (scale, left, top)."""
        w, h = self.get_width(), self.get_height()
        k = min(w / 1920, h / 1080) or 1
        return k, (w - 1920 * k) / 2, (h - 1080 * k) / 2

    def rect(self):
        k, left, top = self.view()
        x, y, w, h = self.get_box()
        return left + x * k, top + y * k, w * k, h * k

    def _inside(self, px, py):
        x, y, w, h = self.rect()
        return x <= px <= x + w and y <= py <= y + h

    def _set_over(self, on):
        if on != self.over:
            self.over = on
            self.set_cursor_from_name("grab" if on else None)
            self.queue_draw()

    def _hover(self, _c, x, y):
        self._set_over(self._inside(x, y))

    def _begin(self, g, x, y):
        self.held = self._inside(x, y)
        if not self.held:
            g.set_state(Gtk.EventSequenceState.DENIED)
            return
        self.start = self.get_box()[:2]
        self.set_cursor_from_name("grabbing")

    def _update(self, _g, dx, dy):
        if self.held:
            k = self.view()[0]
            self.moved(self.start[0] + dx / k, self.start[1] + dy / k)
            self.queue_draw()

    def _end(self, *_):
        if self.held:
            self.held = False
            self.set_cursor_from_name("grab")
            self.dropped()
            self.queue_draw()

    def do_snapshot(self, snap):
        if not (self.held or self.over):
            return
        r = Graphene.Rect().init(*self.rect())
        shape = Gsk.RoundedRect()
        shape.init_from_rect(r, 14)
        snap.append_border(shape, [2.5] * 4, [self.white] * 4)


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
