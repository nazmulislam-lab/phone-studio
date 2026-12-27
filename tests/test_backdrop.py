"""Background tests with a made-up camera and a made-up outline; no phone and no real person."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import backdrop, mixer  # noqa: E402
from phone_studio.media import H264_CAPS  # noqa: E402
import test_mixer  # noqa: E402
from test_recorder import make, probe  # noqa: E402


def top_half(self, sample, late=False):
    """Pretends the person is the top half of what people see."""
    self.frames += 1
    self.mask = np.zeros((self.mh, self.mw), np.float32)
    self.mask[:self.mh // 2] = 1
    self.small_rgb = np.full((self.mh, self.mw, 3), (0, 200, 0), np.uint8)


class BackdropTest(unittest.TestCase):
    run_mix, rgb, colour = (getattr(test_mixer.MixerTest, n) for n in ("run_mix", "rgb", "colour"))

    @classmethod
    def setUpClass(cls):
        cls.red, _ = make("videotestsrc num-buffers=240 pattern=red ! video/x-raw,width=1280,height=720,framerate=30/1,format=I420 "
                          f"! x264enc tune=zerolatency speed-preset=ultrafast key-int-max=15 ! {H264_CAPS}")
        cls.real = backdrop.Backdrop.look
        backdrop.Backdrop.look = top_half

    @classmethod
    def tearDownClass(cls):
        backdrop.Backdrop.look = cls.real

    def film(self, back, screen=None, turn=0, change=None, **kw):
        old = mixer.Mixer
        mixer.Mixer = lambda *a: old(*a, turn=turn, cut=True)
        try:
            return self.run_mix(mixer.Look(back=back, **kw), screen, change)
        finally:
            mixer.Mixer = old

    def test_colour_behind_then_original(self):
        f = self.film("#0000ff", change=lambda k: setattr(k, "back", "none"))
        n = probe(f)["video"]
        self.assertGreater(n, 2.6)
        self.assertEqual([self.colour(f, .3, 640, y) for y in (100, 300, 420, 650)], ["red", "red", "blue", "blue"])
        self.assertEqual(self.colour(f, n - .3, 640, 650), "red")

    def test_every_turn(self):
        for turn in (90, 180, 270):
            f = self.film("#0000ff", turn=turn)
            w, h = (720, 1280) if turn != 180 else (1280, 720)
            self.assertEqual([self.colour(f, .5, w // 2, y) for y in (60, h // 2 - 50, h // 2 + 50, h - 60)], ["red", "red", "blue", "blue"], turn)

    def test_only_the_person_on_top_of_a_screen(self):
        f = self.film("clear", test_mixer.BLUE, size=.4)
        x, y, w, h = mixer.box(mixer.Look(size=.4), 16 / 9)
        self.assertEqual(self.colour(f, .5, x + w // 2, y + h // 4), "red")
        self.assertEqual(self.colour(f, .5, x + w // 2, y + h * 3 // 4), "blue")

    def test_no_flash_when_switching(self):
        f = self.film("clear", test_mixer.BLUE, change=lambda k: setattr(k, "back", "#ff0000"), size=.4)
        x, y, w, h = mixer.box(mixer.Look(size=.4), 16 / 9)
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(f), "-vf", f"crop=8:8:{x + w // 2}:{y + h * 3 // 4},scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
        seen = ["red" if r > 150 > b else "blue" if b > 150 > r else (r, g, b) for r, g, b in zip(raw[::3], raw[1::3], raw[2::3])]
        self.assertEqual(set(seen), {"red", "blue"})
        self.assertEqual(sum(a != b for a, b in zip(seen, seen[1:])), 1)

    def test_blur_uses_the_room(self):
        f = self.film("blur")
        r, g, b = self.rgb(f, .5, 640, 650)
        self.assertTrue(g > 150 and r < 60 and b < 60, (r, g, b))
        self.assertEqual(self.colour(f, .5, 640, 100), "red")


class PiecesTest(unittest.TestCase):
    def test_models_run(self):
        for turn, shape in ((0, (256, 456)), (90, (456, 256))):
            b = backdrop.Backdrop(turn)
            self.assertEqual((b.mh, b.mw), shape)
            y = (b.find_upright if turn else b.find_wide)(np.zeros((*shape, 3), np.uint8))
            self.assertEqual(y.shape, shape)
            self.assertTrue(0 <= y.min() and y.max() <= 1)

    def test_upright_follows_the_person(self):
        b, head = backdrop.Backdrop(90), [200]
        full = lambda: (np.arange(456)[:, None] >= head[0]) * np.ones((1, 256), np.float32)  # noqa: E731
        marked = np.repeat(np.arange(456, dtype=np.int32)[:, None, None], 256, 1)  # every row carries its own number
        b.find = lambda rows: full()[rows[:, 0, 0]]
        for place in (200, 60, 0, 300):
            head[0] = place
            for _ in range(80):
                b.frames += 1
                got = b.find_upright(marked)
            self.assertLess(np.abs(got - full()).max(), .01, place)

    def test_sideways_follows_the_person(self):
        b, left = backdrop.Backdrop(0), [100]
        full = lambda: np.ones((256, 1), np.float32) * ((np.arange(456) >= left[0]) & (np.arange(456) < left[0] + 150))  # noqa: E731
        marked = np.repeat(np.arange(456, dtype=np.int32)[None, :, None], 256, 0)
        b.find = lambda cols: full()[:, cols[0, :, 0]].astype(np.float32)
        for place in (100, 300, 0, 160):
            left[0] = place
            for _ in range(60):
                b.frames += 1
                got = b.find_wide(marked)
            self.assertLess(np.abs(got - full()).max(), .01, place)

    def test_busy_computer_never_freezes_the_outline(self):
        """With pictures always waiting, at least every other one still gets a new outline."""
        seen = []

        class Busy:
            def get_by_name(self, _n): return self
            def get_property(self, _n): return 3
            def emit(self, _n): return self
            def small(self, _s, late): seen.append(late)
        m = mixer.Mixer.__new__(mixer.Mixer)
        m.pipe = m.cut = Busy()
        m.late = False
        for _ in range(6):
            m._small(Busy())
        self.assertEqual(seen, [True, False] * 3)

    def test_notices_a_person_on_their_side(self):
        b = backdrop.Backdrop(0)
        rgb = np.zeros((b.mh, b.mw, 3), np.uint8)
        nothing, person = np.zeros((b.mh, b.mw), np.float32), np.ones((b.mh, b.mw), np.float32)
        b.find = lambda _rgb: person
        self.assertTrue(b._lying(rgb, nothing))
        self.assertFalse(b._lying(rgb, person))
        b.find = lambda _rgb: nothing
        self.assertFalse(b._lying(rgb, nothing))

    def test_built_in_pictures(self):
        self.assertGreaterEqual(len(backdrop.PICTURES), 6)
        for _, p in backdrop.PICTURES:
            for size in ((960, 540), (540, 960)):
                self.assertEqual(backdrop.picture(str(p), *size).shape, (size[1], size[0], 3))

    def test_missing_picture_does_not_stop_the_camera(self):
        b = backdrop.Backdrop()
        b.back = str(Path(tempfile.gettempdir()) / "not-there.jpg")
        self.assertEqual(b._strip(1280, 720, False)[0].shape, (360, 1280))

    def test_when_it_is_needed(self):
        self.assertEqual([backdrop.wanted(b, s) for b, s in (("none", True), ("clear", False), ("clear", True), ("blur", False))], [False, False, True, True])


if __name__ == "__main__":
    unittest.main()
