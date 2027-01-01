"""Finds the person in every picture, so something else can be put behind them. Runs on this computer only.

The picture, the person's outline and the new background travel to the graphics chip as one taller
picture: the camera on top, and a strip below it holding the other two. They can never drift apart.
"""
import contextlib
import os
import threading
from pathlib import Path

import gi
import numpy as np

from .media import Gst

gi.require_version("GstVideo", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GstVideo  # noqa: E402

HERE = Path(__file__).parent
NONE, BLUR, CLEAR = "none", "blur", "clear"
COLOURS = [("Graphite", "#2c2c2e"), ("White", "#f2f2f4"), ("Blue", "#1d4ed8"), ("Green", "#0f766e")]
PICTURES = [(p.stem.split("-", 1)[1].replace("-", " ").capitalize(), p) for p in sorted((HERE / "backgrounds").glob("*.jpg"))]
MARK = {CLEAR: 88, BLUR: 154, NONE: 220}  # what to do with a picture is written in the picture itself, as a grey patch (16 = background)
SMALL = (128, 72)  # the blurred room needs no more detail than this
TALL = 456  # the long side of the outline; the short side is 256


def wanted(back, screen):
    """Does this choice need the person cut out? No background at all only makes sense on top of a screen."""
    return back != NONE and (screen or back != CLEAR)


def missing():
    """Why backgrounds cannot be used here, or None."""
    try:
        load_runtime()
    except ImportError:
        return "Backgrounds need one more package. Run ./install.sh again."
    return None


def load_runtime():
    global ort
    if "ort" not in globals():
        import importlib.util
        if not importlib.util.find_spec("onnxruntime"):
            raise ImportError("onnxruntime")
        with quiet():
            import onnxruntime
        ort = onnxruntime
    return ort


@contextlib.contextmanager
def quiet():
    """Ubuntu's build of ONNX Runtime prints pages of harmless warnings the first time it is used."""
    nowhere, old = os.open(os.devnull, os.O_WRONLY), os.dup(2)
    os.dup2(nowhere, 2)
    try:
        yield
    finally:
        os.dup2(old, 2)
        os.close(old)
        os.close(nowhere)


def picture(back, width, height):
    """A background as an RGB array that fills width x height. Works for colours and for picture files."""
    if back.startswith("#"):
        return np.full((height, width, 3), [int(back[i:i + 2], 16) for i in (1, 3, 5)], np.uint8)
    p = GdkPixbuf.Pixbuf.new_from_file(back)
    p = p.apply_embedded_orientation() or p
    k = max(width / p.get_width(), height / p.get_height())
    w, h = max(width, round(p.get_width() * k)), max(height, round(p.get_height() * k))
    p = p.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
    n, stride = p.get_n_channels(), p.get_rowstride()
    raw = np.frombuffer(p.read_pixel_bytes().get_data(), np.uint8)
    a = np.lib.stride_tricks.as_strided(raw, (h, w, n), (stride, n, 1))
    x, y = (w - width) // 2, (h - height) // 2
    a = a[y:y + height, x:x + width]
    if n == 4:  # see-through parts become black
        a = (a[..., :3] * (a[..., 3:] / 255.0)).astype(np.uint8)
    return np.ascontiguousarray(a[..., :3])


def to_yuv(rgb, old_tv):
    """RGB to the video colour format. old_tv: the older BT.601 colours."""
    kr, kb = (.299, .114) if old_tv else (.2126, .0722)
    c = rgb.astype(np.float32) / 255
    y = c @ np.array([kr, 1 - kr - kb, kb], np.float32)
    half = c.reshape(c.shape[0] // 2, 2, c.shape[1] // 2, 2, 3).mean((1, 3))
    yh = half @ np.array([kr, 1 - kr - kb, kb], np.float32)
    u, v = (half[..., 2] - yh) / (2 - 2 * kb), (half[..., 0] - yh) / (2 - 2 * kr)
    return [(16.5 + 219 * y).astype(np.uint8), (128.5 + 224 * u).astype(np.uint8), (128.5 + 224 * v).astype(np.uint8)]


def soften(a, r):
    """Blur a (height, width, channels) array by averaging, twice."""
    for axis in (0, 1, 0, 1):
        n = a.shape[axis]
        c = np.cumsum(np.concatenate([np.zeros_like(a.take([0], axis)), a], axis), axis, dtype=np.float32)
        hi, lo = np.minimum(np.arange(n) + r + 1, n), np.maximum(np.arange(n) - r, 0)
        a = (c.take(hi, axis) - c.take(lo, axis)) / (hi - lo).reshape([-1 if i == axis else 1 for i in range(3)])
    return a


class Backdrop:
    """Give it a small and a full picture for every frame; it returns the taller, combined picture."""

    def __init__(self, turn=0):
        self.turn = turn
        self.upright = turn in (90, 270)
        o = load_runtime().SessionOptions()
        o.intra_op_num_threads, o.log_severity_level = 1, 3
        with quiet():
            self.net = ort.InferenceSession(str(HERE / "vendor" / "person-tall.onnx"), o, providers=["CPUExecutionProvider"])
        self.name = self.net.get_inputs()[0].name
        self.mh, self.mw = (TALL, 256) if self.upright else (256, TALL)  # the outline's size
        self.y = self.lower = None  # upright: where the upper square starts, and the lower square's last answer
        self.x = self.all = None  # sideways: where the square around the person starts, and the last look at everything
        self.lock = threading.Lock()
        self.found, self.news = {}, threading.Condition()  # outlines waiting for their full picture
        self.back, self.strip, self.size = NONE, None, None
        self.mask = self.room = self.small_rgb = None
        self.frames = self.skipped = 0
        self.lying = 0
        self.sideways = False  # does the person seem to lie on their side?

    @property
    def unturned(self):
        """The outline's (width, height) before the picture is turned."""
        return (self.mh, self.mw) if self.upright else (self.mw, self.mh)

    def raw(self, a):
        """From the way people see it, back to the way the camera sends it."""
        return np.rot90(a, self.turn // 90)

    def choose(self, back):
        with self.lock:
            if back != self.back:
                self.back, self.strip = back, None

    # ---------- every picture ----------
    def small(self, sample, late=False):
        """Find the person in the small picture, and keep the answer for the full picture of the same moment."""
        try:
            self.look(sample, late)
        finally:
            with self.news:
                self.found[sample.get_buffer().pts] = (self.mask, self.small_rgb)
                while len(self.found) > 12:
                    self.found.pop(next(iter(self.found)))
                self.news.notify_all()

    def look(self, sample, late=False):
        """late: skip this one, to catch up."""
        self.frames += 1
        if self.back == NONE:
            self.mask = None
            return
        if late and self.mask is not None:
            self.skipped += 1
            return
        b = sample.get_buffer()
        ok, info = b.map(Gst.MapFlags.READ)
        if not ok:
            return
        try:
            rgb = np.lib.stride_tricks.as_strided(np.frombuffer(info.data, np.uint8), (self.mh, self.mw, 3), ((self.mw * 3 + 3) // 4 * 4, 3, 1)).copy()
        finally:
            b.unmap(info)
        self.small_rgb = rgb
        new = self.find_upright(rgb) if self.upright else self.find_wide(rgb)
        if self.frames in (30, 60, 90):  # one odd picture is not enough
            self.lying += self._lying(rgb, new)
            self.sideways = self.lying == 3
        if self.mask is None:
            self.mask = new
        else:  # calm the edges when little changes, follow at once when something moves
            step = new - self.mask
            self.mask = self.mask + step * np.clip(.35 + 2 * np.abs(step), 0, 1)

    def _lying(self, rgb, upright):
        """Is much more of a person found after turning the picture? Then the phone stands differently than chosen."""
        side = max(self.mh, self.mw)
        whole = np.full((side, side, 3), 127, np.uint8)
        y, x = (side - self.mh) // 2, (side - self.mw) // 2
        whole[y:y + self.mh, x:x + self.mw] = rgb
        nh, nw = self.net.get_inputs()[0].shape[2:]
        rows, cols = np.arange(nh) * side // nh, np.arange(nw) * side // nw
        size = lambda a: float((a > .7).sum()) / a.size  # noqa: E731
        now = size(upright) * self.mh * self.mw / side ** 2
        return max(size(self.find(np.rot90(whole, k)[rows][:, cols])) for k in (1, 3)) > max(.02, 2 * now)

    def find(self, rgb):
        return self.net.run(None, {self.name: (rgb.astype(np.float32) / 255).transpose(2, 0, 1)[None]})[0][0, 0]

    def find_wide(self, rgb):
        """Arms get lost when a wide picture is squeezed into the model.

        So look at a square around the person, in its true shape, and only beside it at the squeezed picture.
        """
        if self.all is None or self.frames % 4 == 1:  # now and then is enough for the sides
            rough = self.find(rgb[:, np.arange(256) * TALL // 256])
            self.all = rough[:, np.arange(TALL) * 256 // TALL] ** 3  # beside the person, keep only what is certain
            weight = (rough > .5).sum(0)
            if weight.sum() > 200:
                to = float((weight * np.arange(256)).sum() / weight.sum()) * TALL / 256 - 128
                to = min(max(to, 0), TALL - 256)
                far = self.x is None or abs(to - self.x) > 60
                self.x = to if far else self.x + (to - self.x) * .35  # follow gently, but catch up at once
        if self.x is None:  # nobody there
            return self.all
        x = int(self.x)
        k = np.ones(256, np.float32)
        if x > 0:
            k[:24] = np.linspace(0, 1, 24)  # melt the square into the sides
        if x < TALL - 256:
            k[-24:] = np.linspace(1, 0, 24)
        out = self.all.copy()
        out[:, x:x + 256] = self.find(rgb[:, x:x + 256]) * k + out[:, x:x + 256] * (1 - k)
        return out

    def find_upright(self, rgb):
        """An upright picture is too tall for the model, and squeezing it makes people hard to recognise.

        So look at a square that starts just above the head, and at the lowest square for the rest.
        """
        last = TALL - 256
        if self.y is None:  # a rough first look at everything
            rough = self.find(rgb[np.arange(256) * TALL // 256])
            self.y = self._above(rough) * TALL // 256
            self.y = min(max(self.y - 40, 0), last)
        y, out = self.y, np.zeros((TALL, 256), np.float32)
        upper = self.find(rgb[y:y + 256])
        if y < last:
            if self.lower is None or self.frames % 2:  # the lower part moves less, so every other picture is enough
                self.lower = self.find(rgb[last:])
            out[last:] = self.lower
            k = np.linspace(1, 0, y + 256 - last, dtype=np.float32)[:, None]  # melt the two squares together
            upper = upper.copy()
            upper[last - y:] = upper[last - y:] * k + out[last:y + 256] * (1 - k)
        else:
            self.lower = None
        out[y:y + 256] = upper
        top = self._above(upper)
        if top < 12:  # the person reached the edge: follow at once
            self.y = max(y - 40, 0)
        elif top < 256:  # otherwise drift along gently
            self.y = min(max(y + min(max(top - 40, -4), 4), 0), last)
        else:
            self.y = None  # nobody there: search again
        return out

    @staticmethod
    def _above(mask):
        """The first row with a person in it."""
        rows = np.flatnonzero((mask > .5).sum(1) > 5)
        return int(rows[0]) if len(rows) else len(mask)

    def blurred(self, mask, small_rgb):
        """The room without the person, blurred, so no glow is left around them."""
        w, h = SMALL[::-1] if self.upright else SMALL
        ys, xs = (np.arange(h) * self.mh // h), (np.arange(w) * self.mw // w)
        rgb = small_rgb[ys][:, xs].astype(np.float32)
        keep = np.clip(1 - 1.6 * mask[ys][:, xs], .002, 1)[..., None]
        a = soften(np.concatenate([rgb * keep, keep], 2), 5)
        return self.raw(np.clip(a[..., :3] / a[..., 3:], 0, 255).astype(np.uint8))

    def layout(self, w, h):
        """Where the background, the blurred room, the outline and the mark are: (x, y, width, height), as shares of the picture."""
        whole, k = h * 3 // 2, self.thin(w)
        mw, mh = self.unturned
        x = w // 2 + (mw + 16) // k
        return [(x / w, y / whole, bw / w, bh / whole) for x, y, bw, bh in ((0, h, w // 2, h // 2), (x, h, SMALL[0] // k, SMALL[1] // k), (w // 2, h, mw // k, mh // k), (x, h + 96 // k, 32 // k, 32 // k))]

    @staticmethod
    def thin(w):
        """A small picture carries every 2nd dot of the outline, or the strip would not fit."""
        return 1 if w >= 1200 else 2

    def _strip(self, w, h, old_tv):
        planes = [np.full((h // 2 // k, w // k), v, np.uint8) for k, v in ((1, 16), (2, 128), (2, 128))]
        if self.back not in (NONE, BLUR, CLEAR):
            size = (h // 2, w // 2) if self.upright else (w // 2, h // 2)
            try:
                img = picture(self.back, *size)
            except Exception:  # the file was moved or deleted
                img = picture(COLOURS[0][1], *size)
            for p, q in zip(planes, to_yuv(np.ascontiguousarray(self.raw(img)), old_tv)):
                p[:q.shape[0], :q.shape[1]] = q
        k = self.thin(w)
        x = w // 2 + (self.unturned[0] + 16) // k
        planes[0][96 // k:128 // k, x:x + 32 // k] = MARK.get(self.back, 16)
        return planes

    def _outline(self, pts, patience):
        """The outline for this moment. If it was skipped or takes too long, the nearest one there is: a soft edge beats a late face."""
        ready = lambda: any(t >= pts for t in self.found)  # noqa: E731
        with self.news:
            self.news.wait_for(ready, min(max(patience, 0), .3))
            later = [t for t in self.found if t >= pts]
            found = self.found[min(later)] if later else (self.mask, self.small_rgb)
            for t in [t for t in self.found if t <= pts]:
                del self.found[t]
        return found

    def combine(self, sample, patience=.3):
        """The camera picture plus its strip, as one I420 picture. patience: how many seconds the outline may still take."""
        b, caps = sample.get_buffer(), sample.get_caps()
        mask, small_rgb = self._outline(b.pts, patience)
        info = GstVideo.VideoInfo.new_from_caps(caps)
        w, h = info.width, info.height
        meta = GstVideo.buffer_get_video_meta(b)
        offset, stride = (meta.offset, meta.stride) if meta else (info.offset, info.stride)
        old_tv = "601" in (caps.get_structure(0).get_string("colorimetry") or "") or ("709" not in (caps.get_structure(0).get_string("colorimetry") or "") and h < 720)
        with self.lock:
            if self.strip is None or self.size != (w, h):
                self.size, self.strip = (w, h), self._strip(w, h, old_tv)
            strip, back = self.strip, self.back
        whole, thin = h * 3 // 2, self.thin(w)
        out = np.empty(w * whole * 3 // 2, np.uint8)
        full = out[:w * whole].reshape(whole, w), *(out[w * whole:].reshape(2, whole // 2, w // 2))
        ok, m = b.map(Gst.MapFlags.READ)
        if not ok:
            return None
        try:
            data = np.frombuffer(m.data, np.uint8)
            for i, (p, s) in enumerate(zip(full, strip)):
                ph, pw = (h, w) if i == 0 else (h // 2, w // 2)
                p[:ph] = np.lib.stride_tricks.as_strided(data[offset[i]:], (ph, pw), (stride[i], 1))
                p[ph:] = s
        finally:
            b.unmap(m)
        if mask is None and back != NONE:  # chosen a moment ago; the outline comes with the next picture
            full[0][h + 96 // thin:h + 128 // thin, w // 2 + (self.unturned[0] + 16) // thin:][:, :32 // thin] = MARK[NONE]
        if mask is not None:
            a = self.raw(mask[::thin, ::thin])
            full[0][h:h + a.shape[0], w // 2:w // 2 + a.shape[1]] = (16.5 + 219 * np.clip(a, 0, 1)).astype(np.uint8)
            if back == BLUR:
                x = w // 2 + (self.unturned[0] + 16) // thin
                for k, p, q in zip((1, 2, 2), full, to_yuv(self.blurred(mask, small_rgb)[::thin, ::thin], old_tv)):
                    p[h // k:h // k + q.shape[0], x // k:x // k + q.shape[1]] = q
        new = Gst.Buffer.new_wrapped(out.tobytes())
        new.pts, new.duration = b.pts, b.duration
        return new


def taller(caps):
    """The same video format, with room for the strip."""
    c = Gst.Caps.from_string(caps.to_string())
    s = c.get_structure(0)
    c.set_value("height", s.get_int("height")[1] * 3 // 2)
    return c
