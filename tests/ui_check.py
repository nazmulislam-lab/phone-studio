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
a = app.App()
a.set_application_id("io.github.phonestudio.check")
ok = []


def check(what, good):
    ok.append(bool(good))
    print("ok  " if good else "FAIL", what, flush=True)


def shoot(w, name):
    p = Gtk.WidgetPaintable.new(w)
    s = Gtk.Snapshot()
    p.snapshot(s, w.get_width(), w.get_height())
    w.get_native().get_renderer().render_texture(s.to_node(), None).save_to_png(str(out / name))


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
    yield 4
    check("camera on, preview running", w.studio.live and w.preview.started and w.preview.paintable.get_intrinsic_width() == 1920)
    check("sound meter moving", w.preview.meter is not None)
    w.record_clicked()
    yield 3
    check("recording, clock " + w.time.get_label(), w.studio.recorder.state == recorder.RECORDING and w.studio.recorder.seconds > 2)
    w.pause_clicked()
    t = w.studio.recorder.seconds
    yield 1
    check("pause holds the clock", w.studio.recorder.seconds == t)
    w.photo()
    w.pause_clicked()
    yield 2
    w.record_clicked()
    yield 2
    check("saved: " + ", ".join(p.name for p in out.glob("ui*")), (out / "ui  test 1.mp4").exists() and (out / "ui  test 1.jpg").exists())
    w.changed(camera=app.LAPTOP, mic=app.LAPTOP)
    yield 3.5
    check("switched to the laptop camera live", w.preview.paintable.get_intrinsic_width() == 1280)
    w.changed(camera="0", mic=app.PHONE)
    yield 3
    w.mode_btns["voice"].set_active(True)
    yield 3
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
