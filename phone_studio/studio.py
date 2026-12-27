"""The engine behind the window: which camera and mic are on, and where packets go."""
from .laptop import LaptopSource
from .phone import PhoneSource
from .recorder import IDLE, Recorder

NONE, LAPTOP, PHONE = "none", "laptop", "phone"


class Studio:
    def __init__(self, preview, on_error):
        self.preview, self.on_error = preview, on_error
        self.recorder = Recorder()
        self.sources = []
        self.video = self.sound = False
        self.session = 0

    @property
    def live(self):
        return bool(self.sources)

    @property
    def audio_config(self):
        return next((s.audio_config for s in self.sources if s.audio_config), None)

    def turn_on(self, camera, mic, serial=None, size="1920x1080", fps=30, orientation=0):
        """camera: NONE, LAPTOP or a phone camera id. mic: NONE, LAPTOP or PHONE. Blocks for a moment."""
        self.turn_off()
        if camera == NONE and mic == NONE:
            raise RuntimeError("Choose a camera or a microphone first.")
        self.session += 1
        session = self.session
        phone_cam = camera not in (NONE, LAPTOP)
        self.video, self.sound = camera != NONE, mic != NONE
        self.recorder.flush()
        self.preview.start()

        def feed(pkt):
            if session == self.session:
                self.recorder.feed(pkt)
                self.preview.feed(pkt, self.audio_config)

        def error(text):
            if session == self.session:
                self.on_error(text)

        new = []
        if phone_cam or mic == PHONE:
            if not serial:
                raise RuntimeError("Connect your phone first.")
            new.append(PhoneSource(serial, feed, error, camera=camera if phone_cam else None, size=size, fps=fps,
                                   orientation=orientation, mic=mic == PHONE, mbps=30 if size.startswith("3840") else 12))
        if camera == LAPTOP or mic == LAPTOP:
            new.append(LaptopSource(feed, error, camera=camera == LAPTOP, mic=mic == LAPTOP))
        self.sources = new
        try:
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
        self.preview.stop()

    def record(self, folder, name, shift_ms=0):
        if self.sound and not self.audio_config:
            raise RuntimeError("The microphone is still starting. Try again in a second.")
        mixed = len(self.sources) == 2
        self.recorder.start(folder, name, self.video, self.audio_config, shift_ms if mixed else 0)

    @property
    def recording(self):
        return self.recorder.state != IDLE
