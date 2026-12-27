"""Drives the real window with a real phone: python3 tests/ui_check_wifi.py OUTDIR
Uses throwaway settings, and leaves phone Wi-Fi access the way it was."""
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
    import subprocess
    from phone_studio import adb
    yield 3.5
    w = a.get_active_window()
    usb = next(d.serial for d in w.devices if not d.wifi)
    was_on = any(d.wifi for d in w.devices)
    w.dev_row.set_selected([d.serial for d in w.devices].index(usb))
    toast = w.toast
    w.toast = lambda t: (print('     message:', t, flush=True), toast(t))
    check("phone name: " + w.device.label, "Redmi" in w.device.label)
    w.stack.set_visible_child_name("phone")
    w.open_phone_camera()
    yield 5
    check("phone screen window open", w.mirror_proc and w.mirror_proc.poll() is None)
    focus = subprocess.run(["adb", "-s", usb, "shell", "dumpsys window | grep mCurrentFocus"], capture_output=True, text=True).stdout
    check("camera app in front on the phone: " + focus.strip()[-60:], "com.android.camera" in focus)
    test = adb.CAMERA_DIR + "/phone-studio-test.mp4"
    made = out / "made.bin"
    made.write_bytes(os.urandom(3_000_000))
    adb.run("push", str(made), test, serial=usb)
    got, t = out / "phone-studio-test.mp4", time.time()
    while not got.exists() and time.time() - t < 25:
        yield .5
    print(f"     copied after {time.time() - t:.0f}s")
    check("new phone file copied by itself", got.exists() and got.read_bytes() == made.read_bytes())
    adb.run("shell", "rm " + test, serial=usb)
    w.mirror_proc.terminate()
    yield 4
    w.stack.set_visible_child_name("record")
    w.toggle_wifi()
    yield 9
    wifi = next((i for i, d in enumerate(w.devices) if d.wifi), None)
    check("Wi-Fi connected: " + ", ".join(d.label for d in w.devices), wifi is not None)
    if wifi is not None:
        w.dev_row.set_selected(wifi)
        w.name.set_text("wifi")
        w.toggle_power()
        yield 5
        check("camera live over Wi-Fi", w.studio.live and w.preview.started and ":" in w.studio.sources[0].serial)
        w.record_clicked()
        yield 5
        addr = w.device.serial
        subprocess.run(["adb", "disconnect", addr], capture_output=True)  # like walking out of range
        yield 4
        check("lost connection: recording saved, camera off", (out / "wifi.mp4").exists() and not w.studio.live and not w.studio.recording)
        subprocess.run(["adb", "connect", addr], capture_output=True)
        if not was_on:
            adb.disable_wifi(addr)
    yield 2
    shoot(w, "window-colours.png")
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
