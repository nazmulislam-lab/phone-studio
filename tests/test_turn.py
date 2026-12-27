"""Every position must come out the right way round, everywhere. No phone needed."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import mixer, recorder  # noqa: E402
from phone_studio.media import H264_CAPS, VIDEO, Gst, Packet  # noqa: E402
from phone_studio.preview import Preview  # noqa: E402
from test_recorder import make  # noqa: E402

W, H = 640, 360
PIL_TURN = {0: None, 90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}  # PIL counts the other way round


def card():
    """red | green over blue | white"""
    im = Image.new("RGB", (W, H))
    for box, c in (((0, 0), "red"), ((W // 2, 0), "lime"), ((0, H // 2), "blue"), ((W // 2, H // 2), "white")):
        im.paste(Image.new("RGB", (W // 2, H // 2), c), box)
    return im


def corners(im):
    w, h = im.size
    out = ""
    for x, y in ((.25, .25), (.75, .25), (.25, .75), (.75, .75)):
        r, g, b = im.getpixel((int(w * x), int(h * y)))[:3]
        out += "W" if min(r, g, b) > 150 else "RGB"[[r, g, b].index(max(r, g, b))]
    return out


class TurnTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        card().save(cls.dir / "card.png")
        cls.frames, _ = make(f'filesrc location="{cls.dir}/card.png" ! pngdec ! imagefreeze num-buffers=60 ! video/x-raw,framerate=30/1 ! videoconvert '
                             f"! video/x-raw,format=I420 ! x264enc tune=zerolatency key-int-max=15 bitrate=4000 ! {H264_CAPS}")

    def want(self, turn, mirror=False):
        im = card()
        im = im.transpose(PIL_TURN[turn]) if turn else im
        return im.transpose(Image.Transpose.FLIP_LEFT_RIGHT) if mirror else im

    def packets(self, base):
        return [Packet(VIDEO, d, base + i * 33_333_333, k) for i, (d, _p, k) in enumerate(self.frames)]

    def picture(self, path):
        png = self.dir / "frame.png"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-update", "1", str(png)]  # ends on the last frame
                      , check=True)
        return Image.open(png).convert("RGB")

    def record(self, turn, stop=True):
        rec = recorder.Recorder()
        base = time.monotonic_ns()
        rec.clock = lambda: base
        rec.start(self.dir, f"turn {turn}", True, None, turn=turn)
        for p in self.packets(base):
            rec.clock = lambda t=p.pts: t
            rec.feed(p)
        return rec.stop() if stop else rec

    def test_saved_video(self):
        for turn in PIL_TURN:
            im = self.picture(self.record(turn))
            self.assertEqual((im.size, corners(im)), (self.want(turn).size, corners(self.want(turn))), turn)

    def test_rescued_video(self):
        rec = self.record(90, stop=False)
        time.sleep(.5)
        rec.src[VIDEO].end_of_stream()
        time.sleep(1)
        rec.pipe.set_state(Gst.State.NULL)
        self.assertIn(".turn90", rec.part.name)
        saved = recorder.recover(self.dir)[0]
        self.assertEqual(saved.name, "turn 90 (recovered).mp4")
        self.assertEqual(corners(self.picture(saved)), corners(self.want(90)))

    def test_photo(self):
        for turn in PIL_TURN:
            p = Preview(lambda _: None)
            p.turn(turn)
            p.pipe.get_by_name("sink").set_property("sync", False)
            p.start()
            for pkt in self.packets(time.monotonic_ns()):
                p.feed(pkt)
            time.sleep(.6)
            self.assertEqual(p.size, self.want(turn).size)
            p.photo(self.dir / "photo.jpg")
            p.stop()
            im = Image.open(self.dir / "photo.jpg").convert("RGB")
            self.assertEqual((im.size, corners(im)), (self.want(turn).size, corners(self.want(turn))), turn)

    def test_live_picture(self):
        for turn in PIL_TURN:
            for mirror in (False, True):
                p = Preview(lambda _: None)
                p.mirror(mirror)
                p.turn(turn)
                n = int(p.pipe.get_by_name("flip").get_property("video-direction"))
                out = self.dir / "flip.png"
                pipe = Gst.parse_launch(f'filesrc location="{self.dir}/card.png" ! pngdec ! videoconvert ! videoflip video-direction={n} ! videoconvert ! pngenc ! filesink location="{out}"')
                pipe.set_state(Gst.State.PLAYING)
                pipe.get_bus().timed_pop_filtered(5 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
                pipe.set_state(Gst.State.NULL)
                self.assertEqual(corners(Image.open(out).convert("RGB")), corners(self.want(turn, mirror)), (turn, mirror))

    def test_mixer(self):
        for screen in (None, "videotestsrc is-live=true pattern=black ! video/x-raw,format=BGRx,width=1280,height=720,framerate=30/1"):
            for turn in PIL_TURN:
                look, got, errors = mixer.Look(shape="square", size=.5, x=0, y=0), [], []
                m = mixer.Mixer(got.append, errors.append, look, screen, turn)
                m.start()
                time.sleep(.2)
                for pkt in self.packets(time.monotonic_ns()):
                    time.sleep(max(0, (pkt.pts - time.monotonic_ns()) / 1e9))
                    m.feed(pkt)
                aspect = m.aspect
                m.stop()
                raw = self.dir / "mix.h264"
                raw.write_bytes(b"".join(p.data for p in got))
                im = self.picture(raw)
                if screen:
                    x, y, w, h = mixer.box(look, aspect)
                    im = im.crop((x, y, x + w, y + h))
                self.assertEqual(errors, [])
                self.assertEqual(corners(im), corners(self.want(turn)), (bool(screen), turn))
                self.assertEqual(im.width > im.height, turn in (0, 180))


if __name__ == "__main__":
    unittest.main()
