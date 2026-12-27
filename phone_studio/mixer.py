"""Draws the finished picture on the graphics chip: colours, zoom, and your face on top of the screen.

Camera packets go in, finished H.264 packets come out. Without a screen it only adjusts the camera picture.
"""
import threading
from dataclasses import dataclass

from .media import H264_CAPS, VIDEO, Gst, Packet, buffer

WIDTH, HEIGHT = 1920, 1080
DELAY = 250 * Gst.MSECOND  # time for the phone's picture to arrive, so face and voice stay together
SHAPES = ("rounded", "circle", "square")
MARGIN = 0.02

SHADER = """#version 100
#ifdef GL_ES
precision mediump float;
#endif
varying vec2 v_texcoord;
uniform sampler2D tex;
uniform float radius, aspect, bright, contrast, warm, cropx, cropy;
void main() {
  vec4 c = texture2D(tex, (v_texcoord - 0.5) * vec2(cropx, cropy) + 0.5);
  c.rgb = (c.rgb - 0.5) * contrast + 0.5 + bright;
  c.r += warm; c.b -= warm;
  float a = 1.0;
  if (radius > 0.0) {
    vec2 p = (abs(v_texcoord - 0.5) - 0.5) * vec2(aspect, 1.0) + radius;
    a = 1.0 - smoothstep(-0.008, 0.0, length(max(p, 0.0)) - radius);
  }
  gl_FragColor = vec4(clamp(c.rgb, 0.0, 1.0) * a, a);
}"""


@dataclass
class Look:
    """Everything that can change while recording."""
    bright: float = 0.0     # -1 to 1
    contrast: float = 0.0   # -1 to 1
    warm: float = 0.0       # -1 to 1
    zoom: float = 1.0       # digital, for cameras without their own zoom
    face: bool = True
    shape: str = "rounded"
    size: float = 0.25      # box width as a share of the picture width
    x: float = 1.0          # 0 = left, 1 = right
    y: float = 1.0          # 0 = top, 1 = bottom


def box(look, camera_aspect):
    """The face box in pixels: (x, y, width, height)."""
    aspect = 1.0 if look.shape == "circle" else camera_aspect
    w = look.size * WIDTH * (1 if aspect >= 1 else 0.6)
    h = w / aspect
    limit = HEIGHT * 0.9
    if h > limit:
        w, h = w * limit / h, limit
    m = MARGIN * WIDTH
    x = m + min(max(look.x, 0), 1) * (WIDTH - w - 2 * m)
    y = m + min(max(look.y, 0), 1) * (HEIGHT - h - 2 * m)
    return round(x), round(y), round(w), round(h)


def encoder(quality):
    """The laptop's video chip if it can, otherwise a fast software encoder."""
    if Gst.ElementFactory.find("vah264lpenc"):
        return f"vah264lpenc rate-control=cqp qpi={quality} qpp={quality + 2} key-int-max=15"
    if Gst.ElementFactory.find("vah264enc"):
        return f"vah264enc rate-control=cqp qpi={quality} qpp={quality + 2} key-int-max=15 b-frames=0"
    return "x264enc speed-preset=ultrafast tune=zerolatency bitrate=12000 key-int-max=15"


class Mixer:
    def __init__(self, on_packet, on_error, look, screen=None, turn=0):
        """screen: a GStreamer source for the screen, or None to adjust the camera only."""
        self.on_packet, self.on_error, self.look, self.screen = on_packet, on_error, look, screen
        self.turned = turn in (90, 270)
        self.aspect = 16 / 9
        self.lock = threading.Lock()
        self.ready = False
        gl = "video/x-raw(memory:GLMemory)"
        camera = (f"appsrc name=cam is-live=true format=time caps={H264_CAPS} ! h264parse ! avdec_h264 name=dec ! queue max-size-buffers=6 max-size-time=0 max-size-bytes=0 "
                  f"! glupload ! glcolorconvert ! {gl},format=RGBA ! glvideoflip method={turn // 90} ! glshader name=look ")
        out = (f"! glcolorconvert ! {gl},format=NV12 ! gldownload ! queue max-size-buffers=4 max-size-time=0 max-size-bytes=0 leaky=downstream ! {encoder(23 if screen else 24)} "
               f"! h264parse config-interval=-1 ! {H264_CAPS} ! appsink name=out emit-signals=true sync=true qos=true max-lateness=-1")
        if screen:
            desc = (f"glvideomixer name=mix latency={DELAY} background=black ! {gl},width={WIDTH},height={HEIGHT},framerate=30/1 {out} "
                    f"{screen} ! queue name=screen max-size-buffers=3 leaky=downstream ! glupload ! glcolorconvert ! mix.sink_0 {camera} ! mix.sink_1")
        else:
            desc = camera + out
        self.pipe = Gst.parse_launch(desc)
        self.pipe.use_clock(Gst.SystemClock.obtain())
        self.shader = self.pipe.get_by_name("look")
        self.shader.set_property("fragment", SHADER)
        self.mix = self.pipe.get_by_name("mix")
        if self.mix:
            self.pads = [self.mix.get_static_pad(f"sink_{i}") for i in (0, 1)]
            self.pads[1].set_property("zorder", 2)
            self.pipe.get_by_name("screen").get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._caps, True)
        self.pipe.get_by_name("dec").get_static_pad("src").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._caps, False)
        self.pipe.get_by_name("out").connect("new-sample", self._sample)
        self.pipe.get_bus().set_sync_handler(self._message)
        self.apply()

    def start(self):
        if self.pipe.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            self.stop()
            raise RuntimeError("The graphics chip could not start the video mixer.")
        self.ready = True

    def feed(self, pkt):
        pipe = self.pipe
        if not self.ready or pipe is None:
            return
        t = pkt.pts - pipe.get_base_time()
        if t >= 0:
            pipe.get_by_name("cam").push_buffer(buffer(pkt.data, t))

    def _caps(self, _pad, info, is_screen):
        event = info.get_event()
        if event.type == Gst.EventType.CAPS:
            s = event.parse_caps().get_structure(0)
            ok_w, w = s.get_int("width")
            ok_h, h = s.get_int("height")
            if ok_w and ok_h and w and h:
                if is_screen:  # keep the shape of whatever is shared, centred
                    k = min(WIDTH / w, HEIGHT / h)
                    sw, sh = round(w * k), round(h * k)
                    for name, v in (("xpos", (WIDTH - sw) // 2), ("ypos", (HEIGHT - sh) // 2), ("width", sw), ("height", sh)):
                        self.pads[0].set_property(name, v)
                else:
                    self.aspect = h / w if self.turned else w / h
                    self.apply()
        return Gst.PadProbeReturn.OK

    def apply(self):
        """Use the current Look. Safe to call at any time, also while recording."""
        k = self.look
        cropx = cropy = 1 / max(1.0, k.zoom)
        radius, aspect = 0.0, self.aspect
        if self.mix:
            x, y, w, h = box(k, self.aspect)
            aspect = w / h
            radius = {"rounded": 0.09, "circle": 0.5, "square": 0.0}[k.shape]
            if k.shape == "circle":
                if self.aspect > 1:
                    cropx /= self.aspect
                else:
                    cropy *= self.aspect
            for name, v in (("xpos", x), ("ypos", y), ("width", w), ("height", h), ("alpha", 1.0 if k.face else 0.0)):
                self.pads[1].set_property(name, v)
        values = dict(radius=radius, aspect=aspect, bright=k.bright * 0.35, contrast=1 + k.contrast * 0.6, warm=k.warm * 0.15, cropx=cropx, cropy=cropy)
        text = "uniforms," + ",".join(f"{n}=(float){v:.5f}" for n, v in values.items())
        self.shader.set_property("uniforms", Gst.Structure.from_string(text)[0])

    def _sample(self, sink):
        s, pipe = sink.emit("pull-sample"), self.pipe
        if s and pipe:
            b = s.get_buffer()
            running = s.get_segment().to_running_time(Gst.Format.TIME, b.pts)
            self.on_packet(Packet(VIDEO, b.extract_dup(0, b.get_size()), running + pipe.get_base_time(), not b.has_flags(Gst.BufferFlags.DELTA_UNIT)))
        return Gst.FlowReturn.OK

    def _message(self, _bus, msg):
        if msg.type == Gst.MessageType.ERROR and self.pipe is not None:
            src = msg.src.get_name() if msg.src else ""
            self.on_error("Screen sharing stopped." if "pipewire" in src else f"Video mixer: {msg.parse_error()[0].message}")
        elif msg.type in (Gst.MessageType.NEED_CONTEXT, Gst.MessageType.HAVE_CONTEXT):
            return Gst.BusSyncReply.PASS
        return Gst.BusSyncReply.DROP

    def stop(self):
        self.ready = False
        pipe, self.pipe = self.pipe, None
        if pipe:
            pipe.set_state(Gst.State.NULL)
