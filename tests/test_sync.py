"""Does the face stay with the voice? Every made-up camera picture carries its number, which is read back from the finished video.

Needs a fairly quiet computer; run it on its own."""
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import backdrop, mixer  # noqa: E402
from phone_studio.media import H264_CAPS, VIDEO, Packet  # noqa: E402
from phone_studio.recorder import Recorder  # noqa: E402
from test_recorder import probe  # noqa: E402

SCREEN = "videotestsrc is-live=true pattern=black ! video/x-raw,format=BGRx,width=1920,height=1080,framerate=30/1"
COUNT, LAG = 180, 130_000_000  # pictures, and how long a phone's picture takes to get here over Wi-Fi


def numbered(i):
    """An upright picture with its number as black and white squares, turned the way a phone sends it."""
    a = np.full((1920, 1080), 60, np.uint8)
    for b in range(12):  # 10 bits, then one always white and one always black
        r, c = divmod(b, 4)
        a[500 + r * 300:780 + r * 300, 40 + c * 250:275 + c * 250] = 235 if b == 10 or b < 10 and i >> b & 1 else 16
    return np.ascontiguousarray(np.rot90(a, 1)).tobytes()


class SyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = b"".join(numbered(i) for i in range(COUNT))
        out = subprocess.run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "1920x1080", "-r", "30", "-i", "-", "-pix_fmt", "yuv420p", "-c:v", "libx264",
                              "-preset", "veryfast", "-tune", "zerolatency", "-g", "15", "-x264-params", "repeat-headers=1:aud=1:scenecut=0", "-f", "h264", "-"], input=raw, capture_output=True).stdout
        mark = b"\x00\x00\x00\x01\x09"
        cls.camera = [mark + x for x in out.split(mark)[1:]]
        assert len(cls.camera) == COUNT
        # the real work of finding a person, but everything counts as one, so the number stays visible
        cls.find = find = backdrop.Backdrop.find
        backdrop.Backdrop.find = lambda self, rgb: np.ones_like(find(self, rgb))

    @classmethod
    def tearDownClass(cls):
        backdrop.Backdrop.find = cls.find

    def play(self, screen, feed, look=None):
        """Send the camera pictures as a phone does. Returns when the first one was filmed, and the finished mixer."""
        look, errors = look or mixer.Look(shape="square", size=.2, back="#1d4ed8"), []
        m = mixer.Mixer(feed, errors.append, look, screen, 90, True)
        m.start()
        time.sleep(1.5)
        t0 = time.monotonic_ns()
        for i, d in enumerate(self.camera):
            time.sleep(max(0, (t0 + i * 33_333_333 + LAG - time.monotonic_ns()) / 1e9))
            m.feed(Packet(VIDEO, d, t0 + i * 33_333_333, i % 15 == 0))
        time.sleep(1)
        m.stop()
        self.assertEqual(errors, [])
        return t0, m, look

    def check(self, screen, fewest):
        got = []
        t0, m, look = self.play(screen, got.append)
        while not got[0].key:
            got.pop(0)
        w, h = (1920, 1080) if screen else (1080, 1920)
        x, y, bw, bh = mixer.box(look, m.aspect) if screen else (0, 0, w, h)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "h264", "-i", "-", "-pix_fmt", "gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-"], input=b"".join(p.data for p in got), capture_output=True).stdout
        late, seen = [], set()
        for p, f in zip(got, np.frombuffer(raw, np.uint8).reshape(-1, h, w)):
            v = [f[int(y + (640 + b // 4 * 300) / 1920 * bh), int(x + (157 + b % 4 * 250) / 1080 * bw)] for b in range(12)]
            if v[10] > 150 and v[11] < 90:
                n = sum((v[b] > 125) << b for b in range(10))
                seen.add(n)
                late.append((p.pts - t0) / 1e6 - n * 33.333)
        late = late[len(late) // 4:]  # starting up may take a moment
        print(f"\n  {self._testMethodName}: face {np.median(late):.0f} ms behind, 9 of 10 within {np.percentile(late, 90):.0f} ms, {len(seen)} of {COUNT} pictures used", flush=True)
        self.assertLess(abs(np.median(late)), 60)
        self.assertLess(np.percentile(late, 90), 120)
        self.assertGreater(len(seen), COUNT * fewest)

    def test_screen_mode(self):
        self.check(SCREEN, .8)

    def test_video_mode(self):
        self.check(None, .7)

    def test_screen_mode_without_the_graphics_chip(self):
        real, mixer.chip_decodes = mixer.chip_decodes, lambda: False
        try:
            self.check(SCREEN, .6)
        finally:
            mixer.chip_decodes = real

    def test_very_short_recording_is_kept(self):
        """Stopped before the first finished picture has come out of the mixer."""
        rec, saved = Recorder(), []

        def press():
            time.sleep(3.5)
            rec.start(Path(tempfile.mkdtemp()), "short", True, None)
            time.sleep(.25)
            saved.append(rec.stop())
        # hold every picture back for most of a second, as a struggling computer would
        t = threading.Thread(target=press)
        t.start()

        def slow(p):
            threading.Timer(.6, rec.feed, [p]).start()
        self.play(SCREEN, slow)
        t.join()
        self.assertIsNotNone(saved[0])
        self.assertGreater(probe(saved[0])["video"], .1)


if __name__ == "__main__":
    unittest.main()
