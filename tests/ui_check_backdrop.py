"""Backgrounds in the real window, with a clip played as the camera: python3 tests/ui_check_backdrop.py OUTDIR CLIP|phone [screen] [upright]
CLIP: a raw .h264 file of a person, 30 pictures a second. Needs no phone and turns no camera on.
upright: the clip lies on its side, as phones send it (a phone must be connected, but is not used).
phone: film with the real phone instead."""
import os, subprocess, sys, tempfile, threading, time  # noqa: E401
from pathlib import Path

os.environ["XDG_CONFIG_HOME"], os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp(), tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import app, backdrop, studio  # noqa: E402
from phone_studio.app import GLib, Gtk  # noqa: E402
from phone_studio.media import H264_CAPS, VIDEO, Gst, Packet  # noqa: E402

out, clip, screen = Path(sys.argv[1]), sys.argv[2], "screen" in sys.argv
real = clip == "phone"
app.DEFAULTS.update(folder=str(out), camera="0" if real or "upright" in sys.argv else app.LAPTOP, mic=app.PHONE if real else app.NONE, turn=1 if "upright" in sys.argv else 0, mode="screen" if screen else "video")
PACKETS = []
if not real:
    pipe = Gst.parse_launch(f"filesrc location={clip} ! h264parse ! {H264_CAPS} ! appsink name=o sync=false")
    pipe.set_state(Gst.State.PLAYING)
    while s := pipe.get_by_name("o").emit("pull-sample"):
        b = s.get_buffer()
        PACKETS.append((b.extract_dup(0, b.get_size()), not b.has_flags(Gst.BufferFlags.DELTA_UNIT)))
    pipe.set_state(Gst.State.NULL)


class ClipCamera:
    audio_config, camera, on = None, None, False

    def __init__(self, *args, **_kw):
        self.feed = next(x for x in args if callable(x))

    def start(self):
        self.on = True
        threading.Thread(target=self.play, daemon=True).start()

    def play(self):
        t0, i = time.monotonic_ns(), 0
        while self.on:
            data, key = PACKETS[i % len(PACKETS)]
            t = t0 + i * 33_333_333
            time.sleep(max(0, (t - time.monotonic_ns()) / 1e9))
            self.feed(Packet(VIDEO, data, t, key))
            i += 1

    def stop(self):
        self.on = False


class FakeShare:
    active = False

    def __init__(self, closed):
        pass

    def request(self, done, failed):
        self.active = True
        done()

    def source(self):
        return "videotestsrc is-live=true pattern=white ! video/x-raw,format=BGRx,width=1920,height=1080,framerate=30/1"

    def close(self):
        self.active = False


app.ScreenShare = FakeShare
if not real:
    studio.LaptopSource = studio.PhoneSource = ClipCamera
a = app.App()
a.set_application_id("io.github.phonestudio.check" + str(os.getpid()))
ok = []


def check(what, good):
    ok.append(bool(good))
    print("ok  " if good else "FAIL", what, flush=True)


def shoot(w, name):
    node = None
    while not node:
        GLib.MainContext.default().iteration(False)
        s = Gtk.Snapshot()
        Gtk.WidgetPaintable.new(w).snapshot(s, w.get_width(), w.get_height())
        node = s.to_node()
    w.get_native().get_renderer().render_texture(node, None).save_to_png(str(out / name))


def ready(w):
    end = time.time() + 15
    yield .3
    while time.time() < end and not (w.studio.live and not w.starting and w.preview.started):
        yield .1
    yield .8


def pictures(f):
    t = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout
    v = [float(x.strip(",")) for x in t.split()]
    return len(v) / v[-1], max(b - a for a, b in zip(v, v[1:]))


def script():
    yield 4 if real else 2
    w = a.get_active_window()
    said, toast = [], w.toast
    w.toast = lambda t: (said.append(t), print("     message:", t, flush=True), toast(t))
    w.name.set_text("back")
    w.toggle_power()
    yield from ready(w)
    if not screen:
        check("no background: saved exactly as the camera sends it", w.studio.mixer is None)
        w.record_clicked()
        yield 1
        check("a background cannot start in the middle of a plain recording", not w.set_back("blur") and w.look.back == "none")
        w.record_clicked()
        yield 1.5
        (out / "back.mp4").unlink()
    w.set_back("blur")
    yield from ready(w)
    check("blur is on", w.studio.mixer and w.studio.mixer.cut)
    w.backs.popup()
    yield 1
    shoot(w, "live.png")
    shoot(w.backs.get_child(), "menu.png")
    check("Just me is offered only with a screen", w.backs.tiles[backdrop.CLEAR][1].get_visible() == screen)
    w.backs.popdown()
    yield .5
    w.record_clicked()
    yield 1.5
    for back in (["clear"] if screen else []) + [str(backdrop.PICTURES[3][1]), "#1d4ed8", "none", str(backdrop.PICTURES[4][1])]:
        check(f"changed while recording: {Path(back).stem}", w.set_back(back) and w.studio.recording)
        yield 1.2
    w.record_clicked()
    yield .3
    while w.saving:
        yield .1
    yield .3
    f, c = out / "back.mp4", out / "back (camera).mp4"
    check("both files saved", f.exists() and c.exists())
    for x in (f, c):
        rate, gap = pictures(x)
        check(f"{x.name}: {rate:.0f} pictures a second, longest gap {gap:.2f}s", rate > 27 and gap < .2)
    w.photo()
    yield 2.5
    check("photo and its original", (out / "back.jpg").exists() and (out / "back (original).jpg").exists())
    w.backs.add_file(str(backdrop.PICTURES[1][1]))
    yield .6
    own = w.cfg["pictures"][0]
    check("own picture added and used", w.look.back == own and Path(own).exists())
    w.backs.remove_own(own)
    yield from ready(w)
    check("own picture removed, camera back to normal", not Path(own).exists() and w.look.back == "none" and w.studio.live and not (w.studio.mixer and w.studio.mixer.cut))
    if screen:
        w.set_back("clear")
        yield from ready(w)
        w.mode_btns["video"].set_active(True)
        yield from ready(w)
        check("leaving Screen mode turns Just me off", w.look.back == "none" and w.studio.mixer is None)
    print("ALL OK" if all(ok) else "PROBLEMS")
    w.close()
    a.quit()


def step(g):
    try:
        GLib.timeout_add(int(next(g) * 1000), step, g)
    except StopIteration:
        pass
    except Exception:
        import traceback
        traceback.print_exc()
        a.quit()
    return False


a.connect("activate", lambda *_: (a.hold(), step(script())))
a.run(None)
