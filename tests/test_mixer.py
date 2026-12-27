"""Mixer tests with a made-up screen and camera; no phone and no screen sharing."""
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import mixer  # noqa: E402
from phone_studio.media import H264_CAPS, VIDEO, Packet  # noqa: E402
from phone_studio.recorder import Recorder  # noqa: E402
from test_recorder import make, probe  # noqa: E402

BLUE = "videotestsrc is-live=true pattern=blue ! video/x-raw,format=BGRx,width=1280,height=720,framerate=30/1"


class MixerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.red, _ = make("videotestsrc num-buffers=240 pattern=red ! video/x-raw,width=1280,height=720,framerate=30/1,format=I420 "
                          f"! x264enc tune=zerolatency speed-preset=ultrafast key-int-max=15 ! {H264_CAPS}")

    def run_mix(self, look, screen, change=None, seconds=3.0):
        """Film red 'camera' over blue 'screen'; returns the saved file."""
        out, errors = Path(tempfile.mkdtemp()), []
        rec = Recorder()
        m = mixer.Mixer(rec.feed, errors.append, look, screen)
        m.start()
        stop = threading.Event()

        def play():
            t0 = time.monotonic_ns()
            for i, (d, _p, k) in enumerate(self.red):
                t = t0 + i * 33_333_333
                time.sleep(max(0, (t - time.monotonic_ns()) / 1e9))
                if stop.is_set():
                    return
                m.feed(Packet(VIDEO, d, t, k))
        th = threading.Thread(target=play)
        th.start()
        time.sleep(1.2)
        rec.start(out, "mix", True, None)
        time.sleep(seconds / 2)
        if change:
            change(look)
            m.apply()
        time.sleep(seconds / 2)
        stop.set()
        th.join()
        f = rec.stop()
        m.stop()
        self.assertEqual(errors, [])
        return f

    def rgb(self, f, at, x, y):
        return subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(f), "-frames:v", "1", "-vf", f"crop=8:8:{x}:{y},scale=1:1",
                              "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout

    def colour(self, f, at, x, y):
        raw = self.rgb(f, at, x, y)
        r, _g, b = raw
        return "red" if r > 150 > b else "blue" if b > 150 > r else tuple(raw)

    def test_face_moves_while_recording(self):
        f = self.run_mix(mixer.Look(), BLUE, lambda k: (setattr(k, "x", 0.0), setattr(k, "y", 0.0)))
        n = probe(f)["video"]
        self.assertGreater(n, 2.6)
        self.assertEqual(self.colour(f, .3, 1640, 900), "red")
        self.assertEqual(self.colour(f, .3, 250, 150), "blue")
        self.assertEqual(self.colour(f, n - .3, 1640, 900), "blue")
        self.assertEqual(self.colour(f, n - .3, 250, 150), "red")

    def test_circle_and_hidden(self):
        look = mixer.Look(shape="circle", size=.3)
        x, y, w, h = mixer.box(look, 16 / 9)
        f = self.run_mix(look, BLUE, lambda k: setattr(k, "face", False))
        n = probe(f)["video"]
        self.assertEqual(self.colour(f, .3, x + w // 2, y + h // 2), "red")
        self.assertEqual(self.colour(f, .3, x + 12, y + 12), "blue")  # the corner is cut off
        self.assertEqual(self.colour(f, n - .3, x + w // 2, y + h // 2), "blue")

    def test_brightness_without_screen(self):
        f = self.run_mix(mixer.Look(), None, lambda k: setattr(k, "bright", 1.0))
        n = probe(f)["video"]
        self.assertLess(self.rgb(f, .3, 600, 300)[1], 30)
        self.assertGreater(self.rgb(f, n - .3, 600, 300)[1], 60)


class BoxTest(unittest.TestCase):
    def test_box_always_stays_on_screen(self):
        for shape in mixer.SHAPES:
            for aspect in (16 / 9, 9 / 16):
                for size in (.1, .25, .5):
                    for x in (-1, 0, .5, 1, 2):
                        a, b, w, h = mixer.box(mixer.Look(shape=shape, size=size, x=x, y=x), aspect)
                        self.assertTrue(a >= 0 and b >= 0 and a + w <= 1920 and b + h <= 1080, (shape, aspect, size, x))


if __name__ == "__main__":
    unittest.main()
