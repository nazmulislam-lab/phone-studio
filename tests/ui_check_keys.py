"""Keys from another app, in the real window with the laptop's camera: python3 tests/ui_check_keys.py OUTDIR [screen]"""
import os, sys, tempfile  # noqa: E401
from pathlib import Path

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import app, recorder  # noqa: E402
from phone_studio.app import Gdk, GLib  # noqa: E402

out, screen = Path(sys.argv[1]), "screen" in sys.argv
app.DEFAULTS.update(folder=str(out), camera=app.LAPTOP, mic=app.NONE, mode="screen" if screen else "video")


class FakeShare:  # stands in for the desktop's "choose what to share" window
    active = False

    def __init__(self, closed):
        pass

    def request(self, done, failed):
        self.active = True
        done()

    def source(self):
        return "videotestsrc is-live=true ! video/x-raw,format=BGRx,width=1280,height=720,framerate=30/1"

    def close(self):
        self.active = False


app.ScreenShare = FakeShare
a = app.App()
a.set_application_id("io.github.phonestudio.check" + str(os.getpid()))
ok, notes = [], []
a.send_notification = lambda _id, n: notes.append(n)


def check(what, good):
    ok.append(bool(good))
    print("ok  " if good else "FAIL", what, flush=True)


def until(good, most=15):
    while most > 0 and not good():
        most -= .1
        yield .1
    yield .3


def script():
    yield 2
    w = a.get_active_window()
    w.is_active = lambda: False  # as if another app were in front
    r = lambda: w.studio.recorder.state  # noqa: E731
    started = lambda: w.studio.recording and all(x.state == recorder.RECORDING for x in w.studio.recorders)  # noqa: E731  pictures are really arriving
    w.stack.set_visible_child_name("library")
    w.pressed_afar("record")
    yield from until(started)
    check("starts with the camera off and the Library page open", w.studio.recording)
    yield 1.5
    w.pressed_afar("pause")
    yield .5
    check("pauses", r() == recorder.PAUSED and w.tray.state == "paused")
    w.pressed_afar("pause")
    yield from until(started)
    check("resumes", w.studio.recording and r() != recorder.PAUSED and w.tray.state == "recording")
    check(f"notifications while recording: {len(notes)}", len(notes) == (0 if screen else 3))
    w.pressed_afar("record")
    yield from until(lambda: not w.studio.recording and not w.saving)
    files = list(out.glob("*.mp4"))
    check(f"stops and saves {[f.name for f in files]}", len(files) == (2 if screen else 1) and not list(out.glob(".*part*")))
    check("the top bar icon is back to ready", w.tray.state == "ready")
    check("says it was saved", len(notes) == (1 if screen else 4))
    w.pressed_afar("pause")
    check("pause does nothing when not recording", not w.studio.recording)
    w.stack.set_visible_child_name("record")
    w.set_focus(None)
    w.key(None, Gdk.KEY_space, 0, 0)
    yield from until(started)
    check("Space starts", w.studio.recording)
    yield 1.5
    w.key(None, Gdk.KEY_space, 0, 0)
    yield from until(lambda: not w.studio.recording and not w.saving)
    check("Space stops and saves", len(list(out.glob("*.mp4"))) == 2 * len(files))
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
