"""Makes the pictures and GIFs in docs/ by clicking through the real window with made-up video. No phone needed.

    python3 tools/demo_tour.py ARTDIR FRAMESDIR     film the tour (about a minute)
    python3 tools/demo_gifs.py FRAMESDIR docs       turn it into GIFs

Add a phone's serial number to film a short clip of yourself with the real phone instead:

    python3 tools/demo_tour.py ARTDIR FRAMESDIR SERIAL [upright]
    python3 tools/demo_gifs.py FRAMESDIR docs hero

Use "rehearse" as the serial number to try that clip with the made-up video first.
"""
import faulthandler
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

faulthandler.dump_traceback_later(112, exit=True)
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import adb, app, backdrop, mixer, phone, studio  # noqa: E402
from phone_studio.app import Gdk, GLib, Gtk  # noqa: E402
from phone_studio.media import AUDIO, H264_CAPS, VIDEO, Gst, Packet  # noqa: E402

art, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
shutil.rmtree(out, ignore_errors=True)
out.mkdir(parents=True)
STEP = 0.1  # seconds between pictures
home = Path(tempfile.mkdtemp()) / "Phone Studio"
home.mkdir()


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


shutil.copy(art / "presenter.mp4", home / "Lesson 1 (camera).mp4")
shutil.copy(art / "presenter.png", home / "Thumbnail photo.png")
ff("-loop", 1, "-i", art / "slide.png", "-i", art / "presenter.mp4", "-filter_complex", "[1]scale=480:-1[f];[0][f]overlay=1400:780,scale=960:-2,format=yuv420p", "-t", 8, "-preset", "ultrafast", home / "Lesson 1.mp4")
ff("-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*190*t)*pow(abs(sin(2.3*t)*sin(7.1*t+1)),0.7)':s=48000:d=40", "-ac", 2, "-c:a", "aac", home / "Podcast idea.m4a")
for i, f in enumerate(("Podcast idea.m4a", "Thumbnail photo.png", "Lesson 1 (camera).mp4", "Lesson 1.mp4")):
    os.utime(home / f, (time.time() - 3600 * (4 - i),) * 2)


class FakePhone:
    audio_config = bytes.fromhex("1190")
    real_zoom = None

    def __init__(self, serial, feed, err, camera=None, mic=True, **_):
        self.feed, self.camera, self.mic, self.on = feed, camera, mic, True

    def start(self):
        if self.camera is not None:
            threading.Thread(target=self.play, args=(VIDEO, f"{art}/presenter.mp4", f"h264parse config-interval=-1 ! {H264_CAPS}", 33_333_333), daemon=True).start()
        if self.mic:
            threading.Thread(target=self.play, args=(AUDIO, home / "Podcast idea.m4a", "aacparse ! audio/mpeg,stream-format=raw", 21_333_333), daemon=True).start()

    def play(self, kind, path, parse, gap):
        pipe = Gst.parse_launch(f'filesrc location="{path}" ! qtdemux ! {parse} ! appsink name=s sync=false')
        pipe.set_state(Gst.State.PLAYING)
        frames = []
        while (s := pipe.get_by_name("s").emit("pull-sample")) is not None:
            b = s.get_buffer()
            frames.append((b.extract_dup(0, b.get_size()), not b.has_flags(Gst.BufferFlags.DELTA_UNIT)))
        pipe.set_state(Gst.State.NULL)
        t0, i = time.monotonic_ns(), 0
        while self.on:
            t = t0 + i * gap
            time.sleep(max(0, (t - time.monotonic_ns()) / 1e9))
            data, key = frames[i % len(frames)]
            self.feed(Packet(kind, data, t, key))
            i += 1

    def stop(self):
        self.on = False

    def set_zoom(self, z):  # a real phone zooms by itself; here the mixer does it
        if W.studio.mixer:
            W.look.zoom = z
            W.studio.mixer.apply()

    def zoom_limit(self):
        return None

    def set_torch(self, on):
        pass


class FakeShare:
    active = False

    def __init__(self, closed):
        pass

    def request(self, done, failed):
        self.active = True
        done()

    def source(self):
        return f'filesrc location="{art}/slide.png" ! pngdec ! imagefreeze is-live=true ! video/x-raw,framerate=30/1 ! videoconvert ! video/x-raw,format=BGRx'

    def close(self):
        self.active = False


REAL = sys.argv[3] if len(sys.argv) > 3 else None
app.ScreenShare = FakeShare
if REAL:
    app.DEFAULTS.update(turn=int("upright" in sys.argv), look={"bright": .1})
if REAL in (None, "rehearse"):
    studio.PhoneSource = FakePhone
app.DEFAULTS["folder"] = str(home)
adb.devices_named = lambda: [adb.Device(REAL or "demo", "device", "My Android phone")]
phone.cameras = lambda s: [("0", "Back camera"), ("1", "Front camera")]
A = app.App()
A.set_application_id("io.github.phonestudio.tour")
W = None
mouse = [560.0, 500.0]
frames, state = [], {"part": "", "text": "", "still": "", "down": False, "pop": None}


# ---------- filming ----------
def picture(widget):
    s = Gtk.Snapshot()
    Gtk.WidgetPaintable.new(widget).snapshot(s, widget.get_width(), widget.get_height())
    return s.to_node()


def grab():
    node = picture(W)
    if not node:
        return
    r = W.get_native().get_renderer()
    t = r.render_texture(node, None)
    n = len(frames)
    info = dict(n=n, t=time.monotonic(), part=state["part"], text=state["text"], still=state["still"], down=state["down"], off=not W.preview.started, x=mouse[0], y=mouse[1], w=t.get_width(), h=t.get_height())
    (out / f"{n:04}.raw").write_bytes(t.save_to_tiff_bytes().get_data())
    pop = state["pop"]
    if pop and pop.get_mapped():
        pn = picture(pop)
        if pn:
            p = pop.get_renderer().render_texture(pn, None)
            ox, oy = W.get_surface_transform()
            px, py = pop.get_surface_transform()
            (out / f"{n:04}p.raw").write_bytes(p.save_to_tiff_bytes().get_data())
            info["pop"] = [pop.get_surface().get_position_x() - ox + px, pop.get_surface().get_position_y() - oy + py]
    state["still"] = ""
    frames.append(info)


def wait(sec):
    end = time.monotonic() + sec
    while time.monotonic() < end:
        t = time.monotonic()
        grab()
        yield max(0.005, STEP - (time.monotonic() - t))


def spot(widget, fx=.5, fy=.5):
    root = widget.get_native()
    ok, b = widget.compute_bounds(root)
    x, y = b.get_x() + b.get_width() * fx, b.get_y() + b.get_height() * fy
    if root is not W:
        ox, oy = W.get_surface_transform()
        px, py = root.get_surface_transform()
        x += root.get_surface().get_position_x() - ox + px
        y += root.get_surface().get_position_y() - oy + py
    return x, y


def go(x, y, sec=.6, during=None):
    x0, y0, t0 = *mouse, time.monotonic()
    while True:
        k = min(1, (time.monotonic() - t0) / sec)
        e = k * k * (3 - 2 * k)
        mouse[:] = [x0 + (x - x0) * e, y0 + (y - y0) * e]
        if during:
            during(e)
        yield from wait(.01)
        if k == 1:
            return


def click(widget, action, fx=.5, fy=.5):
    yield from go(*spot(widget, fx, fy))
    state["down"] = True
    yield from wait(.15)
    action()
    state["down"] = False
    yield from wait(.1)


def slide(scale, to, sec=1.0):
    adj = scale.get_adjustment()
    lo, hi, start = adj.get_lower(), adj.get_upper(), scale.get_value()
    pos = lambda v: .04 + .92 * (v - lo) / (hi - lo)  # noqa: E731
    yield from go(*spot(scale, pos(start), .5), .4)
    state["down"] = True
    _, y = spot(scale, 0, .5)
    x = spot(scale, pos(to), .5)[0]
    yield from go(x, y, sec, lambda e: scale.set_value(start + (to - start) * e))
    state["down"] = False


def part(name, text):
    state.update(part=name, text=text)


def drag_face(x, y, sec=1.1):
    """Move the box so its top left corner is at (x, y) in the 1920x1080 picture."""
    h = W.handle
    bx, by, bw, bh = h.get_box()
    k, left, top = h.view()
    root = spot(h, 0, 0)
    at = lambda a, b: (root[0] + left + (a + bw / 2) * k, root[1] + top + (b + bh / 2) * k)  # noqa: E731
    yield from go(*at(bx, by), .6)
    h.over = state["down"] = True

    def move(e):
        W.face_moved(bx + (x - bx) * e, by + (y - by) * e)
        h.queue_draw()
    yield from go(*at(x, y), sec, move)
    W.face_dropped()
    h.over = state["down"] = False
    h.queue_draw()
    yield from wait(.3)


# ---------- the tour ----------
def tour():
    global W
    yield 2.5
    W = A.get_active_window()
    W.cfg["folder"] = "~/Videos/Phone Studio"
    W.folder_row.set_subtitle("~/Videos/Phone Studio")
    W.cfg["folder"] = str(home)
    names = iter(["My first video", "Thumbnail", "Lesson 2", "Voice note", "x", "y"])
    W.new_name = lambda: next(names)

    part("video", "Turn on your phone's camera")
    yield from wait(.8)
    yield from click(W.on_btn, W.toggle_power)
    for _ in range(40):
        if W.preview.started:
            break
        yield .1
    yield from wait(1)
    part("video", "Press the red button to record")
    yield from click(W.shutter, W.record_clicked)
    yield from wait(2)
    state["still"] = "recording"
    part("video", "Pause and resume in the same video")
    yield from click(W.hold, W.pause_clicked)
    yield from wait(1.1)
    yield from click(W.hold, W.pause_clicked)
    yield from wait(1)
    part("video", "Stop, and it's saved on your computer")
    yield from click(W.shutter, W.record_clicked)
    yield from wait(1.6)

    part("photo", "Take a photo")
    yield from click(W.mode_btns["photo"], lambda: W.mode_btns["photo"].set_active(True))
    yield from click(W.shutter, W.shutter_clicked)
    yield from wait(1.4)

    part("settings", "Set up Wi-Fi, quality and upright video")
    yield from click(W.gear, lambda: W.gear.set_active(True))
    yield from go(950, 380, .6)
    yield from wait(1.6)
    state["still"] = "settings"
    yield from click(W.gear, lambda: W.gear.set_active(False))
    yield from wait(.3)

    part("screen", "Record your screen with your face on it")
    W.toggle_power()
    yield .6
    yield from click(W.mode_btns["screen"], lambda: W.mode_btns["screen"].set_active(True))
    yield from wait(.5)
    yield from click(W.on_btn, W.toggle_power)
    for _ in range(60):
        if W.preview.started and W.studio.live:
            break
        yield .1
    yield .8
    yield from wait(.7)
    yield from click(W.shutter, W.record_clicked)
    yield from wait(.6)
    part("screen", "Drag your face anywhere with the mouse")
    bw, bh = W.handle.get_box()[2:]
    m = mixer.MARGIN * mixer.WIDTH
    yield from drag_face(1920 - bw - m, m)
    yield from wait(.4)
    yield from drag_face(m, 1080 - bh - m, .9)

    part("tune", "Change its size and shape while recording")
    yield from click(W.tune, W.tune.popup)
    state["pop"] = W.tune.get_popover()
    yield from wait(.5)
    shapes, sizes = [], []

    def find(w):
        if isinstance(w, Gtk.ToggleButton) and w.get_label() == "Circle":
            shapes.append(w)
        if isinstance(w, Gtk.Scale) and abs(w.get_adjustment().get_upper() - .5) < .001:
            sizes.append(w)
        c = w.get_first_child()
        while c:
            find(c)
            c = c.get_next_sibling()
    find(W.tune.get_popover())
    yield from slide(sizes[0], .34, .8)
    yield from click(shapes[0], lambda: shapes[0].set_active(True))
    yield from slide(sizes[0], .21, .8)
    yield from wait(.5)
    part("tune", "Zoom, light, brightness and warmth")
    yield from slide(W.zoom_scale, 2.0, .9)
    yield from slide(W.colour["warm"], .7, .7)
    yield from slide(W.colour["bright"], .25, .6)
    yield from wait(.7)
    W.tune.popdown()
    state["pop"] = None
    part("screen2", "You get two files: finished, and face only")
    yield from click(W.shutter, W.record_clicked)
    yield from wait(2)

    part("voice", "Record your voice only")
    yield from click(W.mode_btns["voice"], lambda: W.mode_btns["voice"].set_active(True))
    for _ in range(40):
        if W.studio.live and not W.starting:
            break
        yield .1
    yield 1
    yield from click(W.shutter, W.record_clicked)
    yield from wait(3)
    state["still"] = "voice"
    yield from click(W.shutter, W.record_clicked)
    yield from wait(.8)

    part("phone", "Use your phone's own camera app")
    tabs = {}

    def find_tabs(w):
        if isinstance(w, Gtk.Label) and w.get_label() in ("Phone App", "Library") and w.get_native() is W and w.get_mapped() and spot(w)[1] < 50:
            tabs[w.get_label()] = w
        c = w.get_first_child()
        while c:
            find_tabs(c)
            c = c.get_next_sibling()
    find_tabs(W)
    yield from click(tabs["Phone App"], lambda: W.stack.set_visible_child_name("phone"))
    yield from go(560, 337, .6)
    yield from wait(1.8)
    state["still"] = "phone"
    yield from wait(.2)

    part("library", "Find everything in your Library")
    yield from click(tabs["Library"], lambda: W.stack.set_visible_child_name("library"))
    yield from go(420, 220, .7)
    yield from wait(2.2)
    state["still"] = "library"
    yield from wait(.2)
    (out / "frames.json").write_text(json.dumps(frames))
    print(f"{len(frames)} pictures over {frames[-1]['t'] - frames[0]['t']:.0f}s")
    W.close()
    yield 2.5
    A.quit()


def live():
    for _ in range(120):
        if W.preview.started and W.studio.live and not W.starting:
            return
        yield .1


def real_tour():
    """A short clip with a real person in front of the phone."""
    global W
    yield 2.5
    W = A.get_active_window()
    names = iter(["Intro", "Lesson 1", "x"])
    W.new_name = lambda: next(names)
    keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    keys.connect("key-pressed", lambda *_: Gdk.EVENT_STOP)  # typing in another window must not press buttons here
    W.add_controller(keys)
    W.backs.set_autohide(False)
    mouse[:] = [700.0, 420.0]
    part("pair", "Scan the code with your phone. No cable")
    W.pair_dialog()
    yield .6
    yield from wait(2.2)
    W.get_visible_dialog().close()
    yield .8
    W.toggle_power()
    yield from live()
    yield 1.2
    pictures = {name: str(file) for name, file in backdrop.PICTURES}

    def choose(back, look=1.0):
        """Pick a background from the menu, then close it to see the result."""
        yield from click(W.back_btn, W.back_btn.popup)
        yield .25
        state["pop"] = W.backs
        yield from wait(.3)
        yield from go(*spot(W.backs.tiles[back][0]))
        state["down"] = True
        yield from wait(.15)
        state["down"] = False
        W.set_back(back)
        yield .2
        yield from live()  # the first background restarts the camera for a moment
        yield from wait(.3)
        W.backs.popdown()
        state["pop"] = None
        yield from wait(look)

    part("video", "Use your phone as the camera")
    yield from wait(1.2)
    part("back", "Blur your room")
    yield from choose(backdrop.BLUR, .6)
    yield from click(W.shutter, W.record_clicked)
    yield from wait(.8)
    part("back", "Change your background while you record")
    yield from choose(pictures["Studio"], 1.4)
    yield from choose(pictures["Office"], 1.4)
    yield from click(W.shutter, W.record_clicked)
    yield .5
    while W.saving:
        yield .1
    W.mode_btns["screen"].set_active(True)
    yield 1
    for i in range(300):  # a real phone needs a moment to start again
        if W.studio.live and not W.starting and W.studio.mixer and W.preview.started:
            break
        if not W.studio.live and not W.starting and i % 30 == 0:
            W.toggle_power()
        yield .1
    yield 1.5
    if W.message:
        W.message.dismiss()
    yield .5
    W.look.size = .46 if W.cfg["turn"] == 0 else .24
    W.studio.mixer.apply()
    W.handle.queue_draw()
    part("screen", "Share your screen with you on it")
    yield from wait(1)
    part("screen", "Just me: only you, on top of your screen")
    yield from choose(backdrop.CLEAR, .6)
    yield from click(W.shutter, W.record_clicked)
    yield from wait(1.2)
    part("move", "Drag yourself anywhere with the mouse")
    bw, bh = W.handle.get_box()[2:]
    yield from drag_face(40, 1080 - bh)
    yield from wait(.8)
    yield from drag_face(1920 - bw - 40, 1080 - bh)
    part("screen", "Every take is saved on your computer")
    yield from click(W.shutter, W.record_clicked)
    yield from wait(2)
    (out / "frames.json").write_text(json.dumps(frames))
    print(f"{len(frames)} pictures over {frames[-1]['t'] - frames[0]['t']:.0f}s")
    W.close()
    yield 2.5
    A.quit()


def step(g):
    try:
        GLib.timeout_add(max(1, int(next(g) * 1000)), step, g)
    except StopIteration:
        pass
    except Exception:
        import traceback
        traceback.print_exc()
        A.quit()
    return False


A.connect("activate", lambda *_: (A.hold(), step(real_tour() if REAL else tour())))
A.run(None)
