"""The engine behind the window: which camera and mic are on, and where packets go."""
import subprocess

from . import backdrop
from .laptop import LaptopSource
from .media import VIDEO
from .mixer import Mixer
from .phone import PhoneSource
from .recorder import IDLE, Recorder

NONE, LAPTOP, PHONE = "none", "laptop", "phone"
MBPS = {"1280x720": 10, "1920x1080": 20, "2560x1440": 32}


class Studio:
    def __init__(self, preview, on_error):
        self.preview, self.on_error = preview, on_error
        self.recorder = Recorder()         # the finished video
        self.camera_recorder = Recorder()  # the untouched camera copy, with a screen or another background
        self.sources, self.mixer = [], None
        self.video = self.sound = self.both = False
        self.session = self.turn = self.recorder_turn = 0

    @property
    def live(self):
        return bool(self.sources)

    @property
    def phone(self):
        return next((s for s in self.sources if isinstance(s, PhoneSource) and s.camera is not None), None)

    @property
    def audio_config(self):
        return next((s.audio_config for s in self.sources if s.audio_config), None)

    def turn_on(self, camera, mic, serial=None, size="1920x1080", fps=30, turn=0, look=None, screen=None, adjust=False, zoom=1.0, torch=False):
        """camera: NONE, LAPTOP or a phone camera id. mic: NONE, LAPTOP or PHONE. Blocks for a moment.

        turn: degrees clockwise to turn the phone's picture. screen: a screen source to put behind the camera. adjust: apply colours from look.
        """
        self.turn_off()
        if camera == NONE and mic == NONE:
            raise RuntimeError("Choose a camera or a microphone first.")
        self.session += 1
        session = self.session
        phone_cam = camera not in (NONE, LAPTOP)
        cut = camera != NONE and look is not None and backdrop.wanted(look.back, bool(screen))
        self.video, self.sound, self.both = camera != NONE, mic != NONE, bool(screen) or cut
        self.recorder.flush()
        self.camera_recorder.flush()
        self.turn = turn if phone_cam else 0
        mixing = camera != NONE and (screen or adjust or cut)  # the mixer turns the picture itself
        self.recorder_turn = 0 if mixing else self.turn
        self.preview.turn(self.recorder_turn)
        self.preview.start()

        def finished(pkt):
            if session == self.session:
                self.recorder.feed(pkt)
                self.preview.feed(pkt, self.audio_config)

        def feed(pkt):
            if session != self.session:
                return
            if self.both:
                self.camera_recorder.feed(pkt)
            if self.mixer and pkt.kind == VIDEO:
                self.mixer.feed(pkt)
            else:
                finished(pkt)

        def error(text):
            if session == self.session:
                self.on_error(text)

        new = []
        if phone_cam or mic == PHONE:
            if not serial:
                raise RuntimeError("Connect your phone first.")
            new.append(PhoneSource(serial, feed, error, camera=camera if phone_cam else None, size=size, fps=fps,
                                   mic=mic == PHONE, mbps=MBPS.get(size, 20), zoom=zoom, torch=torch))
        if camera == LAPTOP or mic == LAPTOP:
            new.append(LaptopSource(feed, error, camera=camera == LAPTOP, mic=mic == LAPTOP))
        try:
            if mixing:
                self.mixer = Mixer(finished, error, look, screen, self.turn, cut, bool(screen or adjust))
                self.mixer.start()
            self.sources = new
            for s in new:
                s.start()
        except Exception:
            self.turn_off()
            raise

    def turn_off(self):
        self.session += 1
        old, self.sources = self.sources, []
        for s in old:
            s.stop()
        mixer, self.mixer = self.mixer, None
        if mixer:
            mixer.stop()
        self.preview.stop()

    def original_photo(self, path):
        """The newest untouched camera picture, saved next to a photo with another background."""
        with self.camera_recorder.lock:
            data = b"".join(p.data for p in self.camera_recorder.gop)
        flip = {90: ["-vf", "transpose=clock"], 180: ["-vf", "hflip,vflip"], 270: ["-vf", "transpose=cclock"]}.get(self.turn, [])
        p = subprocess.run(["ffmpeg", "-v", "error", "-f", "h264", "-i", "-", *flip, "-q:v", "2", "-update", "1", "-n", str(path)], input=data, capture_output=True)
        if p.returncode or not path.exists():
            raise RuntimeError("Could not save the original photo.")

    # ---------- recording ----------
    @property
    def recorders(self):
        return [r for r in (self.recorder, self.camera_recorder) if r.state != IDLE]

    @property
    def recording(self):
        return self.recorder.state != IDLE

    def record(self, folder, name, shift_ms=0):
        if self.sound and not self.audio_config:
            raise RuntimeError("The microphone is still starting. Try again in a second.")
        shift = shift_ms if len(self.sources) == 2 else 0
        self.recorder.start(folder, name, self.video, self.audio_config, shift, self.recorder_turn)
        if self.both:
            self.camera_recorder.start(folder, f"{name} (camera)", True, self.audio_config, shift, self.turn)

    def pause(self):
        for r in self.recorders:
            r.pause()

    def resume(self):
        for r in self.recorders:
            r.resume()

    def stop(self):
        """Save everything. Returns the finished files. Blocks, so use a worker thread."""
        saved, problem = [], None
        for r in self.recorders:
            try:
                saved.append(r.stop())
            except Exception as e:  # still save the other file
                problem = e
        saved = [p for p in saved if p]
        if problem and not saved:
            raise problem
        return saved
