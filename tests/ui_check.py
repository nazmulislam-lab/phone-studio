"""Drives the real window with a real phone: python3 tests/ui_check.py OUTDIR
Uses throwaway settings, and saves a picture of the window with the camera OFF."""
import os, sys, tempfile, time  # noqa: E401
from pathlib import Path

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import app, recorder  # noqa: E402
from phone_studio.app import GLib, Gtk  # noqa: E402

out = Path(sys.argv[1])
app.DEFAULTS["folder"] = str(out)
upright = "upright" in sys.argv  # add "upright" to test Reels and Shorts
app.DEFAULTS["turn"] = 1 if upright else 0
a = app.App()
a.set_application_id("io.github.phonestudio.check")
ok = []


def check(what, good):
    ok.append(bool(good))
    print("ok  " if good else "FAIL", what, flush=True)


def shoot(w, name):
    node = None
    while not node:  # nothing to picture while the window is being redrawn
        GLib.MainContext.default().iteration(False)
        s = Gtk.Snapshot()
        Gtk.WidgetPaintable.new(w).snapshot(s, w.get_width(), w.get_height())
        node = s.to_node()
    w.get_native().get_renderer().render_texture(node, None).save_to_png(str(out / name))


def ready(w, extra=lambda: True):
    """Wait until the camera is really live, however busy the computer is (at most 15 s)."""
    end = time.time() + 15
    while time.time() < end and not (w.studio.live and not w.starting and w.preview.started and extra()):
        yield .1
    yield .5


def script():
    yield 3.5
    w = a.get_active_window()
    check("phone found: " + (w.device.label if w.device else "none"), w.device)
    check("cameras: " + ", ".join(n for _, n in w.cams), len(w.cams) >= 3)
    for page in ("record", "phone", "library"):
        w.stack.set_visible_child_name(page)
        yield .6
        shoot(w, f"window-{page}.png")
    w.stack.set_visible_child_name("record")
    w.name.set_text("ui: test/1")
    w.toggle_power()
    yield from ready(w)
    check("camera on, preview running", w.studio.live and w.preview.started and max(w.preview.size) == 1920 and (w.preview.size[0] < w.preview.size[1]) == upright)
    check("sound meter moving", w.preview.meter is not None)
    w.record_clicked()
    yield 3
    check("recording, clock " + w.time.get_label(), w.studio.recorder.state == recorder.RECORDING and w.studio.recorder.seconds > 2)
    w.pause_clicked()
    pressed = w.studio.recorder.seconds
    yield .5  # pictures filmed just before pause still arrive
    t = w.studio.recorder.seconds
    yield 1
    check(f"pause holds the clock (settled after {t - pressed:.2f}s)", w.studio.recorder.seconds == t and t - pressed < .5)
    w.photo()
    w.pause_clicked()
    yield 2
    w.record_clicked()
    yield 2
    check("saved: " + ", ".join(p.name for p in out.glob("ui*")), (out / "ui  test 1.mp4").exists() and (out / "ui  test 1.jpg").exists())
    w.changed(camera=app.LAPTOP, mic=app.LAPTOP)
    yield 1
    yield from ready(w)
    check("switched to the laptop camera live", w.preview.size[0] == 1280)
    w.changed(camera="0", mic=app.PHONE)
    yield 1
    yield from ready(w)
    w.mode_btns["voice"].set_active(True)
    yield 1
    end = time.time() + 15
    while time.time() < end and not (w.studio.live and not w.starting and w.studio.audio_config):
        yield .1
    yield .5
    w.record_clicked()
    yield 2
    w.close()  # closing mid-recording must still save
    yield 2.5
    check("closing the window saved the voice recording", (out / "ui  test 1.m4a").exists())
    print("ALL OK" if all(ok) else "PROBLEMS")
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
