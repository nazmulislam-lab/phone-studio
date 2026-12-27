"""Screen mode in the real window, with a made-up screen: python3 tests/ui_check_screen.py OUTDIR [laptop]"""
import os, subprocess, sys, tempfile, time  # noqa: E401
from pathlib import Path

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import app, mixer, recorder  # noqa: E402
from phone_studio.app import GLib  # noqa: E402

out, laptop = Path(sys.argv[1]), "laptop" in sys.argv
app.DEFAULTS.update(folder=str(out), mode="screen", camera=app.LAPTOP if laptop else "0", mic=app.LAPTOP if laptop else app.PHONE)
app.DEFAULTS["turn"] = 1 if "upright" in sys.argv else 0


class FakeShare:  # stands in for the desktop's "choose what to share" window
    active = False

    def __init__(self, closed):
        self.closed = closed

    def request(self, done, failed):
        self.active = True
        done()

    def source(self):
        return "videotestsrc is-live=true pattern=smpte ! video/x-raw,format=BGRx,width=1920,height=1200,framerate=30/1"

    def close(self):
        self.active = False


app.ScreenShare = FakeShare
a = app.App()
a.set_application_id("io.github.phonestudio.check" + str(os.getpid()))
ok = []


def check(what, good):
    ok.append(bool(good))
    print("ok  " if good else "FAIL", what, flush=True)


def length(f):
    """Seconds of picture, seconds of sound, and the longest freeze between two pictures."""
    def p(kind):
        t = subprocess.run(["ffprobe", "-v", "error", "-select_streams", kind, "-show_entries", "packet=pts_time", "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout
        return [float(x.strip(",")) for x in t.split()]
    v, s = p("v"), p("a")
    return v[-1], s[-1], max(b - a for a, b in zip(v, v[1:]))


def ready(w, extra=lambda: True):
    """Wait until the camera is really live, however busy the computer is (at most 15 s)."""
    end = time.time() + 15
    while time.time() < end and not (w.studio.live and not w.starting and w.preview.started and extra()):
        yield .1
    yield .5


def script():
    yield 4
    w = a.get_active_window()
    toast = w.toast
    w.toast = lambda t: (print("     message:", t, flush=True), toast(t))
    w.name.set_text("lesson")
    w.toggle_power()
    yield from ready(w)
    check("screen mode live", w.studio.live and w.studio.mixer and w.preview.started and w.preview.size[0] == 1920)
    cpu, t = time.process_time(), time.time()
    w.record_clicked()
    yield 2
    x, y, bw, bh = mixer.box(w.look, w.studio.mixer.aspect)
    w.face_moved(x - 900, y - 300)
    w.face_dropped()
    check(f"face dragged to {w.look.x:.2f}, {w.look.y:.2f}", 0 < w.look.x < 1 and 0 < w.look.y < 1)
    w.set_zoom(2.0)
    yield 1.5
    if w.studio.phone:
        check(f"phone zoom while recording: {w.studio.phone.real_zoom}", 1.8 < (w.studio.phone.real_zoom or 0) < 2.2)
        w.set_torch(True)
        yield .7
        w.set_torch(False)
        yield .8
        check("phone light switched on and off", sum("torch" in x for x in w.studio.phone.log) >= 2)
        w.set_zoom(8)
        yield 1.5
        print("     zoom limit:", w.studio.phone.real_zoom, "slider now", round(w.zoom_scale.get_value(), 1))
    w.pause_clicked()
    yield 1
    check("both files pause", {r.state for r in w.studio.recorders} == {recorder.PAUSED} and len(w.studio.recorders) == 2)
    w.pause_clicked()
    yield 2
    print(f"     processor use while recording: {100 * (time.process_time() - cpu) / (time.time() - t):.0f}% of 400%")
    want = w.studio.recorder.seconds
    w.record_clicked()
    yield 3
    f, c = out / "lesson.mp4", out / "lesson (camera).mp4"
    took = 5.5 if laptop else 8.5
    for x in (f, c):
        v, s, gap = length(x)
        check(f"{x.name}: picture {v:.1f}s, sound {s:.1f}s, longest freeze {gap:.2f}s (pressed for about {took}s)", abs(v - s) < .25 and took - .5 < v < took + 3 and gap < .35)
    w.mode_btns["video"].set_active(True)
    yield 1
    yield from ready(w)
    check("back to plain video", w.studio.live and w.studio.mixer is None)
    w.changed(adjust=True)
    yield 1
    yield from ready(w)
    check("colours in video mode", w.studio.mixer is not None and w.preview.started)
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
