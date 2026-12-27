"""Recorder tests with generated picture and sound; no phone needed."""
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import adb, phone, recorder  # noqa: E402
from phone_studio.media import AUDIO, H264_CAPS, VIDEO, Gst, Packet  # noqa: E402


def make(desc):
    """Run a pipeline to the end and return (samples, codec_data)."""
    pipe = Gst.parse_launch(desc + " ! appsink name=s sync=false")
    pipe.set_state(Gst.State.PLAYING)
    out, cfg = [], None
    while (s := pipe.get_by_name("s").emit("pull-sample")) is not None:
        b = s.get_buffer()
        cd = s.get_caps().get_structure(0).get_value("codec_data")
        cfg = cfg or (cd and cd.extract_dup(0, cd.get_size()))
        out.append((b.extract_dup(0, b.get_size()), b.pts, not b.has_flags(Gst.BufferFlags.DELTA_UNIT)))
    pipe.set_state(Gst.State.NULL)
    return out, cfg


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration,start_time:format=duration",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    d = json.loads(out)
    return {s["codec_type"]: float(s["duration"]) for s in d["streams"]}


class RecorderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        v, _ = make("videotestsrc num-buffers=300 ! video/x-raw,width=320,height=240,framerate=30/1,format=I420 "
                    f"! x264enc tune=zerolatency key-int-max=30 ! {H264_CAPS}")
        a, cls.cfg = make("audiotestsrc num-buffers=470 samplesperbuffer=1024 ! audio/x-raw,rate=48000,channels=2 "
                          "! avenc_aac ! audio/mpeg,stream-format=raw")
        v0, a0, base = v[0][1], a[0][1], 5 * Gst.SECOND
        cls.packets = sorted([Packet(VIDEO, d, p - v0 + base, k) for d, p, k in v] +
                             [Packet(AUDIO, d, p - a0 + base) for d, p, _ in a], key=lambda p: p.pts)
        cls.base = base

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.rec = recorder.Recorder()
        self.rec.clock = lambda: self.base

    def tearDown(self):
        self.rec.stop()
        self.tmp.cleanup()

    def play(self, start, stop):
        for p in self.packets:
            if start <= (p.pts - self.base) / Gst.SECOND < stop:
                self.rec.clock = lambda t=p.pts: t
                self.rec.feed(p)

    def decodes(self, path):
        p = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"], capture_output=True, text=True)
        self.assertEqual(p.stderr.strip(), "")

    def test_plain(self):
        self.rec.start(self.dir, "take", True, self.cfg)
        self.play(0, 5)
        out = self.rec.stop()
        d = probe(out)
        self.assertEqual(out.name, "take.mp4")
        self.assertAlmostEqual(d["video"], 5, delta=.1)
        self.assertAlmostEqual(d["audio"], 5, delta=.1)
        self.decodes(out)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["take.mp4"])

    def test_pause_leaves_no_gap_and_keeps_sync(self):
        self.rec.start(self.dir, "take", True, self.cfg)
        self.play(0, 2)
        self.rec.pause()
        self.play(2, 6)
        self.rec.resume()
        self.play(6, 8)
        # 2 s, then 2 s, plus the buffered second (5.0 to 6.0) from before "resume"
        self.assertAlmostEqual(self.rec.seconds, 5, delta=.1)
        out = self.rec.stop()
        d = probe(out)
        self.assertAlmostEqual(d["video"], 5, delta=.15)
        self.assertAlmostEqual(d["audio"], d["video"], delta=.1)
        self.decodes(out)

    def test_starts_on_key_frame(self):
        self.rec.start(self.dir, "take", True, self.cfg)
        self.play(1.5, 4)  # the next key frame is at 2.0
        d = probe(self.rec.stop())
        self.assertAlmostEqual(d["video"], 2, delta=.1)
        self.assertAlmostEqual(d["audio"], 2, delta=.1)

    def test_start_mid_stream_uses_the_buffer(self):
        self.play(0, 1.5)  # camera already on; the last key frame was at 1.0
        self.rec.start(self.dir, "take", True, self.cfg)
        self.play(1.5, 4)
        d = probe(self.rec.stop())
        self.assertAlmostEqual(d["video"], 3, delta=.1)
        self.assertAlmostEqual(d["audio"], 3, delta=.1)

    def test_quick_pause_does_not_repeat_picture(self):
        self.rec.start(self.dir, "take", True, self.cfg)
        self.play(0, 2.4)
        self.rec.pause()
        self.play(2.4, 2.6)
        self.rec.resume()
        self.play(2.6, 4)
        out = self.rec.stop()
        self.assertAlmostEqual(probe(out)["video"], 4, delta=.1)
        self.decodes(out)

    def test_late_picture_is_kept_on_pause_and_stop(self):
        """Picture arrives 0.8 s after its sound, as it does from a busy mixer."""
        late = 0.8
        self.rec.start(self.dir, "take", True, self.cfg)
        feed = sorted(self.packets, key=lambda p: p.pts + (late * Gst.SECOND if p.kind == VIDEO else 0))

        def play(a, b):
            for p in feed:
                now = p.pts + (int(late * Gst.SECOND) if p.kind == VIDEO else 0)
                if a <= (now - self.base) / Gst.SECOND < b:
                    self.rec.clock = lambda t=now: t
                    self.rec.feed(p)
        play(0, 3)
        self.rec.pause()
        play(3, 6)
        self.rec.resume()
        play(6, 8)
        threading.Thread(target=lambda: (time.sleep(.1), play(8, 9))).start()
        d = probe(self.rec.stop())
        self.assertAlmostEqual(d["video"], d["audio"], delta=.12)
        self.assertGreater(d["video"], 4.8)
        self.assertLess(d["video"], 6.3)

    def test_voice_only(self):
        self.rec.start(self.dir, "voice", False, self.cfg)
        self.play(0, 3)
        out = self.rec.stop()
        self.assertEqual(out.suffix, ".m4a")
        self.assertAlmostEqual(probe(out)["audio"], 3, delta=.1)

    def test_video_only(self):
        self.rec.start(self.dir, "mute", True, None)
        self.play(0, 3)
        self.assertEqual(list(probe(self.rec.stop())), ["video"])

    def test_never_overwrites(self):
        for want in ("take.mp4", "take 2.mp4"):
            self.rec.start(self.dir, "take", True, self.cfg)
            self.play(0, 1)
            self.assertEqual(self.rec.stop().name, want)

    def test_stop_before_anything_arrives(self):
        self.rec.start(self.dir, "take", True, self.cfg)
        self.assertIsNone(self.rec.stop())
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_crash_recovery(self):
        code = ("import sys,os,time;sys.path[:0]=[%r,%r];import test_recorder as t;from pathlib import Path;"
                "T=t.RecorderTest;T.setUpClass();x=T();x.rec=t.recorder.Recorder();x.rec.clock=lambda:T.base;"
                "x.rec.start(Path(%r),'take',True,T.cfg);x.play(0,8);time.sleep(1);os._exit(9)"
                % (str(Path(__file__).parent), str(Path(__file__).resolve().parents[1]), str(self.dir)))
        subprocess.run([sys.executable, "-c", code])
        saved = recorder.recover(self.dir)
        self.assertEqual([p.name for p in saved], ["take (recovered).mp4"])
        self.assertGreater(probe(saved[0])["video"], 6)


class ClockTest(unittest.TestCase):
    def offsets(self, sleep_us):
        s = phone.PhoneSource("x", None, None)
        s._host_time(AUDIO, 1_000_000)
        a = s._host_time(AUDIO, 1_000_000) - 1_000_000_000
        s._host_time(VIDEO, 1_000_000 + sleep_us)
        return s._host_time(VIDEO, 1_000_000 + sleep_us) - (1_000_000 + sleep_us) * 1000 + sleep_us * 1000 - a

    def test_same_clock_keeps_exact_sync(self):
        self.assertEqual(self.offsets(0), 0)

    def test_after_phone_sleep_the_picture_delay_is_removed(self):
        self.assertAlmostEqual(self.offsets(400_000_000) / 1e6, -90, delta=5)


class AdbTest(unittest.TestCase):
    def test_device_list(self):
        d = adb.parse_devices("List of devices attached\nabc device usb:1 model:Redmi_X device:e\n"
                              "192.168.1.5:5555 device model:Redmi_X\nzzz unauthorized usb:2\n\n")
        self.assertEqual([x.label for x in d], ["USB: Redmi X", "Wi-Fi: Redmi X", "USB: zzz"])
        self.assertEqual(d[2].state, "unauthorized")


if __name__ == "__main__":
    unittest.main()
