"""Live picture and sound meter. Separate from the recording, so it can never damage a file."""
import subprocess
import threading

from .media import AUDIO, H264_CAPS, VIDEO, Gst, aac_caps, buffer


class Preview:
    def __init__(self, on_level):
        self.on_level = on_level
        self.lock = threading.Lock()
        self.meter = None
        self.started = False
        self.pipe = Gst.parse_launch(
            f"appsrc name=src format=time is-live=true caps={H264_CAPS} ! h264parse ! avdec_h264 name=dec ! tee name=t "
            "t. ! queue leaky=downstream max-size-buffers=2 ! videoflip name=flip ! videoscale method=lanczos n-threads=2 ! capsfilter name=fit ! videoconvert ! gtk4paintablesink name=sink sync=false "
            "t. ! queue leaky=downstream max-size-buffers=2 ! fakesink name=last sync=false enable-last-sample=true")
        self.src = self.pipe.get_by_name("src")
        self.mirrored, self.turned = False, 0
        self.size = self.room = (0, 0)  # the video's real size, and the space it is shown in
        self.pipe.get_by_name("dec").get_static_pad("src").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._caps)
        self.paintable = self.pipe.get_by_name("sink").get_property("paintable")

    def _caps(self, _pad, info):
        event = info.get_event()
        if event.type == Gst.EventType.CAPS:
            s = event.parse_caps().get_structure(0)
            size = (s.get_int("width")[1], s.get_int("height")[1])
            self.size = size[::-1] if self.turned in (90, 270) else size
            self._fit()
        return Gst.PadProbeReturn.OK

    def fit(self, width, height):
        """Shrink to exactly the space on screen. Leaving that to the screen drawing blurs tall video. (0, 0) = off."""
        if (width, height) != self.room:
            self.room = (width, height)
            self._fit()

    def _fit(self):
        (w, h), (rw, rh) = self.size, self.room
        k = min(rw / w, rh / h) if w and h and rw > 1 and rh > 1 else 1
        caps = "video/x-raw"
        if k < 1:
            caps += f",width={max(2, round(w * k / 2) * 2)},height={max(2, round(h * k / 2) * 2)},pixel-aspect-ratio=1/1"
        self.pipe.get_by_name("fit").set_property("caps", Gst.Caps.from_string(caps))

    def mirror(self, on):
        self.mirrored = on
        self._flip()

    def turn(self, degrees):
        """Turn the picture clockwise."""
        self.turned = degrees
        self._flip()

    def _flip(self):
        # GStreamer's numbers for "turn", and for "turn, then swap left and right"
        plain, mirrored = {0: (0, 4), 90: (1, 6), 180: (2, 5), 270: (3, 7)}[self.turned]
        self.pipe.get_by_name("flip").set_property("video-direction", mirrored if self.mirrored else plain)

    def start(self):
        self.started = False
        self.pipe.set_state(Gst.State.PLAYING)

    def stop(self):
        self.started = False
        self.pipe.set_state(Gst.State.NULL)
        with self.lock:
            meter, self.meter = self.meter, None
        if meter:
            meter.set_state(Gst.State.NULL)

    def feed(self, pkt, audio_config=None):
        if pkt.kind == VIDEO:
            self.started = self.started or pkt.key
            if self.started:
                self.src.push_buffer(buffer(pkt.data, pkt.pts))
        elif audio_config:
            with self.lock:
                if self.meter is None:
                    self.meter = self._make_meter(audio_config)
                self.meter.get_by_name("src").push_buffer(buffer(pkt.data, pkt.pts))

    def _make_meter(self, config):
        pipe = Gst.parse_launch("appsrc name=src format=time ! avdec_aac ! audioconvert ! level interval=80000000 ! fakesink sync=false")
        pipe.get_by_name("src").set_property("caps", Gst.Caps.from_string(aac_caps(config)))
        pipe.get_bus().set_sync_handler(self._message)
        pipe.set_state(Gst.State.PLAYING)
        return pipe

    def _message(self, _bus, msg):
        s = msg.get_structure()
        if msg.type == Gst.MessageType.ELEMENT and s and s.get_name() == "level":
            self.on_level(max(s.get_value("peak")))
        return Gst.BusSyncReply.DROP

    def photo(self, path):
        """Save the current picture as a JPEG."""
        import gi
        gi.require_version("GstVideo", "1.0")
        from gi.repository import GstVideo
        sample = self.pipe.get_by_name("last").get_property("last-sample")
        if sample is None:
            raise RuntimeError("No picture yet.")
        turned = self.turned
        kind = "image/png" if turned else "image/jpeg"  # png loses nothing before the turn
        b = GstVideo.video_convert_sample(sample, Gst.Caps.from_string(kind), 5 * Gst.SECOND).get_buffer()
        data = b.extract_dup(0, b.get_size())
        if turned:
            flip = {90: "transpose=clock", 180: "hflip,vflip", 270: "transpose=cclock"}[turned]
            p = subprocess.run(["ffmpeg", "-v", "error", "-f", "png_pipe", "-i", "-", "-vf", flip, "-q:v", "2", "-f", "mjpeg", "-"], input=data, capture_output=True)
            if p.returncode:
                raise RuntimeError("Could not save the photo.")
            data = p.stdout
        path.write_bytes(data)
