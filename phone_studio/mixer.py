"""Draws the finished picture on the graphics chip: colours, zoom, and your face on top of the screen.

Camera packets go in, finished H.264 packets come out. Without a screen it only adjusts the camera picture.
"""
import functools
import threading
from dataclasses import dataclass

from . import backdrop
from .media import H264_CAPS, VIDEO, Gst, Packet, buffer

WIDTH, HEIGHT = 1920, 1080
DELAY = 700 * Gst.MSECOND  # how long to wait for the camera's picture. A later one is thrown away, and the face falls behind the voice
DRAWING = 350 * Gst.MSECOND  # the part of DELAY kept for everything after the person is found
SHAPES = ("rounded", "circle", "square")
MARGIN = 0.02

SHADER = """#version 100
#ifdef GL_ES
precision highp float;
#endif
varying vec2 v_texcoord;
uniform sampler2D tex;
uniform float radius, aspect, bright, contrast, warm, cropx, cropy;
uniform float cut, turn, bx, by, bw, bh, sx, sy, sw, sh, mx, my, mw, mh, kx, ky, tx, ty;
// between the way the camera sends the picture and the way people see it
vec2 seen(vec2 v) { return turn < 0.5 ? v : turn < 1.5 ? vec2(1.0 - v.y, v.x) : turn < 2.5 ? 1.0 - v : vec2(v.y, 1.0 - v.x); }
vec2 sent(vec2 q) { return turn < 0.5 ? q : turn < 1.5 ? vec2(q.y, 1.0 - q.x) : turn < 2.5 ? 1.0 - q : vec2(1.0 - q.y, q.x); }
float spot(vec2 v) { return texture2D(tex, vec2(mx, my) + clamp(v, 0.6 * vec2(tx, ty), vec2(mw, mh) - 0.6 * vec2(tx, ty))).r; }
// the outline is small; four mixed samples hide its steps
float outline(vec2 v) {
  v *= vec2(mw, mh);
  vec2 a = 0.7 * vec2(tx, ty), b = vec2(a.x, -a.y);
  return 0.25 * (spot(v + a) + spot(v - a) + spot(v + b) + spot(v - b));
}
void main() {
  vec2 v = cut > 0.5 ? seen(v_texcoord) : v_texcoord;
  vec2 q = (v - 0.5) * vec2(cropx, cropy) + 0.5;
  vec4 c;
  float person = 1.0, clear = 0.0;
  vec3 room = vec3(0.0);
  if (cut > 0.5) {
    vec2 r = sent(q);
    c = texture2D(tex, vec2(r.x, min(r.y / 1.5, 1.0 / 1.5 - 0.6 * ty)));
    float mark = texture2D(tex, vec2(kx, ky)).r;  // see MARK in backdrop.py
    if (mark < 0.8) person = smoothstep(0.45, 0.88, outline(r));
    if (mark > 0.15 && mark < 0.48) clear = 1.0;
    bool soft = mark >= 0.48;
    vec2 at = soft ? vec2(sx, sy) : vec2(bx, by), size = soft ? vec2(sw, sh) : vec2(bw, bh);
    room = texture2D(tex, at + clamp(sent(v) * size, vec2(tx, ty), size - vec2(tx, ty))).rgb;
  } else {
    c = texture2D(tex, q);
  }
  c.rgb = (c.rgb - 0.5) * contrast + 0.5 + bright;
  c.r += warm; c.b -= warm;
  c.rgb = clamp(c.rgb, 0.0, 1.0);
  float a = 1.0;
  if (radius > 0.0 && clear < 0.5) {  // with only the person left, there is no box to round
    vec2 p = (abs(v - 0.5) - 0.5) * vec2(aspect, 1.0) + radius;
    a = 1.0 - smoothstep(-0.008, 0.0, length(max(p, 0.0)) - radius);
  }
  if (clear > 0.5) a *= person; else c.rgb = mix(room, c.rgb, person);
  gl_FragColor = vec4(c.rgb * a, a);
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
    back: str = "none"      # what is behind the person: none, blur, clear, a #colour or a picture file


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


@functools.cache
def chip_decodes():
    """Can the graphics chip unpack the camera's video and keep it there? That takes an eighth of the processor time. Tried once, for real."""
    if not Gst.ElementFactory.find("vah264dec"):
        return False
    pipe = Gst.parse_launch("videotestsrc num-buffers=5 ! video/x-raw,format=I420,width=1280,height=720,framerate=30/1 ! x264enc tune=zerolatency speed-preset=ultrafast "
                            "! h264parse ! vah264dec ! video/x-raw(memory:DMABuf) ! glupload ! glcolorconvert ! video/x-raw(memory:GLMemory),format=I420 ! gldownload ! fakesink sync=false")
    try:
        pipe.set_state(Gst.State.PLAYING)
        msg = pipe.get_bus().timed_pop_filtered(4 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
        return bool(msg) and msg.type == Gst.MessageType.EOS
    finally:
        pipe.set_state(Gst.State.NULL)


class Mixer:
    def __init__(self, on_packet, on_error, look, screen=None, turn=0, cut=False, tint=True):
        """screen: a GStreamer source for the screen, or None to adjust the camera only. cut: allow another background. tint: use the colours in look."""
        self.on_packet, self.on_error, self.look, self.screen = on_packet, on_error, look, screen
        self.turned, self.turn = turn in (90, 270), turn
        self.cut = backdrop.Backdrop(turn) if cut else None
        self.frame, self.tint = (1920, 1080), tint
        self.seen, self.sharp = None, False
        self.camera = self.fitted = None  # the camera picture's size, and the size it is worked on
        self.aspect = 16 / 9
        self.lock = threading.Lock()
        self.ready = False
        self.since = None if screen else 0  # when the screen showed its first picture; before that there is only black
        gl = "video/x-raw(memory:GLMemory)"
        overlap = "queue max-size-buffers=3 max-size-time=0 max-size-bytes=0"  # sending, drawing and fetching at the same time
        chip = (screen or not cut) and chip_decodes()  # finding a person at full size means fetching every picture back, which is slower
        decode = "vah264dec name=dec ! video/x-raw(memory:DMABuf)" if chip else "avdec_h264 name=dec"
        self.fit = f"{gl},format=RGBA" if chip else "video/x-raw,format=I420"  # the camera's picture, before its size is known
        camera = (f"appsrc name=cam is-live=true format=time caps={H264_CAPS} ! h264parse ! {decode} ! queue max-size-buffers=4 max-size-time=0 max-size-bytes=0 "
                  f"! glupload ! glcolorconvert ! {gl},format=RGBA ! glvideoflip name=turn method={turn // 90} ! glshader name=look ")
        if cut:
            sw, sh = self.cut.unturned
            # "small" finds the person while "full" builds the previous picture; full then waits for the outline of its own moment
            # a busy computer drops a picture at the first queue, so the delay can never grow
            # with a screen the face must be on time, so the lines are short, and outlines are skipped before pictures are;
            # without one nothing has to wait for it, so every picture is kept
            first, outlines, joined, last, leak = (3, 2, 2, 1, "leaky=downstream") if screen else (4, 3, 10, 2, "")
            resize = (f"glupload ! glcolorconvert ! {gl},format=RGBA ! glcolorscale ! capsfilter name=fit caps={self.fit} ! glcolorconvert ! {gl},format=I420 ! gldownload" if chip
                      else f"videoconvert ! videoscale ! capsfilter name=fit caps={self.fit}")
            camera = (f"appsrc name=cam is-live=true format=time caps={H264_CAPS} ! h264parse ! {decode} ! queue max-size-buffers={first} max-size-time=0 max-size-bytes=0 leaky=downstream "
                      f"! {resize} ! tee name=t t. ! queue name=waiting max-size-buffers={outlines} max-size-time=0 max-size-bytes=0 {leak} ! videoscale add-borders=false ! video/x-raw,width={sw},height={sh},pixel-aspect-ratio=1/1 ! videoflip method={turn // 90} "
                      "! videoconvert ! video/x-raw,format=RGB ! appsink name=small emit-signals=true sync=false async=false "
                      "t. ! queue max-size-buffers=3 max-size-time=0 max-size-bytes=0 ! appsink name=full emit-signals=true sync=false async=false "
                      f"appsrc name=joined is-live=true format=time max-buffers={joined} max-bytes=0 leaky-type=downstream ! queue max-size-buffers={last} max-size-time=0 max-size-bytes=0 {leak} "
                      f"! glupload ! {overlap} {leak} ! glcolorconvert ! {gl},format=RGBA ! glshader name=look ")
            if not screen:
                camera += f"! glcolorscale ! capsfilter name=size caps={gl},format=RGBA "
            camera += f"! glvideoflip name=turn method={turn // 90} "
        out = (f"! glcolorconvert ! {gl},format=NV12 ! {overlap} ! gldownload ! queue max-size-buffers=10 max-size-time=0 max-size-bytes=0 leaky=downstream ! {encoder(23 if screen else 24)} "
               f"! h264parse config-interval=-1 ! {H264_CAPS} ! appsink name=out emit-signals=true sync=false")  # waiting for the exact moment here would overflow the queue
        if screen:
            desc = (f"glvideomixer name=mix latency={DELAY} background=black ! {gl},width={WIDTH},height={HEIGHT},framerate=30/1 {out} "
                    f"{screen} ! queue name=screen max-size-buffers=20 max-size-time=0 max-size-bytes=0 leaky=downstream ! glupload ! glcolorconvert ! mix.sink_0 {camera} ! queue name=face max-size-buffers=20 max-size-time=0 max-size-bytes=0 leaky=downstream ! mix.sink_1")
        else:
            desc = camera + out
        self.pipe = Gst.parse_launch(desc)
        self.pipe.use_clock(Gst.SystemClock.obtain())
        self.shader = self.pipe.get_by_name("look")
        self.shader.set_property("fragment", SHADER)
        self.mix = self.pipe.get_by_name("mix")
        self.pipe.get_by_name("turn").get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_UPSTREAM, self._no_restart)
        if self.mix:
            self.pads = [self.mix.get_static_pad(f"sink_{i}") for i in (0, 1)]
            self.pads[1].set_property("zorder", 2)
            self.pads[0].add_probe(Gst.PadProbeType.BUFFER, self._first)
            self.behind = self.count = 0  # how old the camera's pictures are when they reach the mixer
            self.pads[1].add_probe(Gst.PadProbeType.BUFFER, self._in_time)
            self.pipe.get_by_name("dec").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._ease)
            self.pipe.get_by_name("screen").get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._caps, True)
        self.pipe.get_by_name("dec").get_static_pad("src").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._caps, False)
        self.pipe.get_by_name("out").connect("new-sample", self._sample)
        if cut:
            self.shader.get_static_pad("sink").add_probe(Gst.PadProbeType.EVENT_DOWNSTREAM, self._resized)
            self.late = False
            self.pipe.get_by_name("small").connect("new-sample", self._small)
            self.pipe.get_by_name("full").connect("new-sample", self._full)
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

    def _small(self, sink):
        s, pipe = sink.emit("pull-sample"), self.pipe
        if s and pipe:
            # with pictures waiting, find the person in every other one only; never skip two in a row
            self.late = not self.late and pipe.get_by_name("waiting").get_property("current-level-buffers") >= 2
            self.cut.small(s, late=self.late)
        return Gst.FlowReturn.OK

    def _full(self, sink):
        s, pipe = sink.emit("pull-sample"), self.pipe
        if s and pipe:
            src = pipe.get_by_name("joined")
            if s.get_caps() is not self.seen and (self.seen is None or not s.get_caps().is_equal(self.seen)):
                self.seen = s.get_caps()
                src.set_property("caps", backdrop.taller(self.seen))
            left = DELAY - DRAWING - self._age(s.get_buffer())
            if self.mix and left < -DRAWING:
                return Gst.FlowReturn.OK  # too late to be shown
            b = self.cut.combine(s, left / Gst.SECOND if self.mix else .3)
            if b:
                src.push_buffer(b)
        return Gst.FlowReturn.OK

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
                    self.camera = (w, h)
                    if self.cut:
                        self._resize()
                    else:
                        self.frame = (w, h)
                    size = self.pipe.get_by_name("size")
                    if size:
                        size.set_property("caps", Gst.Caps.from_string(f"video/x-raw(memory:GLMemory),format=RGBA,width={w},height={h},pixel-aspect-ratio=1/1"))
                    self.apply()
        return Gst.PadProbeReturn.OK

    def _resize(self):
        """Work on the camera's picture no larger than it is shown. In a small face box that is a quarter of the work."""
        w, h = self.camera
        if self.mix:
            _, _, bw, bh = box(self.look, self.aspect)
            need = min(bw, bh) * max(1.0, self.look.zoom)
            self.sharp = self.sharp or need > 360  # changing size costs a moment, so never go back down while the camera is on
            short = 720 if self.sharp else 360
            if h > short:
                w, h = round(w * short / h / 4) * 4, short
        if (w, h) != self.fitted:
            self.fitted = (w, h)
            self.pipe.get_by_name("fit").set_property("caps", Gst.Caps.from_string(f"{self.fit},width={w},height={h},pixel-aspect-ratio=1/1"))

    def _resized(self, _pad, info):
        """The first picture of a new size is about to be drawn: only now change where the drawing looks for the strip."""
        event = info.get_event()
        if event.type == Gst.EventType.CAPS:
            s = event.parse_caps().get_structure(0)
            self.frame = (s.get_int("width")[1], s.get_int("height")[1] * 2 // 3)
            self.draw()
        return Gst.PadProbeReturn.OK

    def apply(self):
        """Use the current Look. Safe to call at any time, also while recording."""
        if self.cut and self.camera:
            self._resize()
        self.draw()

    def draw(self):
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
        extra = {}
        if self.cut:
            w, h = self.frame
            self.cut.choose(k.back if self.mix or k.back != backdrop.CLEAR else backdrop.NONE)
            (bx, by, bw, bh), (sx, sy, sw, sh), (mx, my, mw, mh), (kx, ky, kw, kh) = self.cut.layout(w, h)
            extra = dict(cut=1, sx=sx, sy=sy, sw=sw, sh=sh, kx=kx + kw / 2, ky=ky + kh / 2, turn=self.turn // 90,
                         bx=bx, by=by, bw=bw, bh=bh, mx=mx, my=my, mw=mw, mh=mh, tx=1 / w, ty=2 / (3 * h))
        t = 1 if self.tint else 0
        values = dict(radius=radius, aspect=aspect, bright=t * k.bright * 0.35, contrast=1 + t * k.contrast * 0.6, warm=t * k.warm * 0.15, cropx=cropx, cropy=cropy, **extra)
        text = "uniforms," + ",".join(f"{n}=(float){v:.5f}" for n, v in values.items())
        self.shader.set_property("uniforms", Gst.Structure.from_string(text)[0])

    @staticmethod
    def _no_restart(_pad, info):
        """glvideoflip asks everything before it to start over for every picture, which takes longer than the picture lasts."""
        return Gst.PadProbeReturn.DROP if info.get_event().type == Gst.EventType.RECONFIGURE else Gst.PadProbeReturn.OK

    def _age(self, b):
        pipe = self.pipe
        return pipe.get_clock().get_time() - pipe.get_base_time() - b.pts if pipe else 0

    def _in_time(self, _pad, info):
        """The mixer itself removes only one late picture at a time, so after one slow moment the face would stay late for good."""
        self.behind = self._age(info.get_buffer())
        return Gst.PadProbeReturn.DROP if self.behind > DELAY else Gst.PadProbeReturn.OK

    def _ease(self, _pad, _info):
        """When the computer cannot keep up, work on fewer camera pictures until it can. Fewer on time beats all of them late."""
        keep = 1 if self.behind < DELAY * 0.7 else 2 if self.behind < DELAY else 3
        self.count += 1
        return Gst.PadProbeReturn.OK if self.count % keep == 0 else Gst.PadProbeReturn.DROP

    def _first(self, pad, info):
        """The screen's first picture has arrived."""
        self.since = info.get_buffer().pts
        return Gst.PadProbeReturn.REMOVE

    def _sample(self, sink):
        s, pipe = sink.emit("pull-sample"), self.pipe
        if s and pipe:
            b = s.get_buffer()
            running = s.get_segment().to_running_time(Gst.Format.TIME, b.pts)
            if self.since is None or running < self.since:
                return Gst.FlowReturn.OK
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
