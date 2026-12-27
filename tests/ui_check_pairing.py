"""The pairing window with a pretend phone: python3 tests/ui_check_pairing.py OUTDIR (needs zbarimg)"""
import os, subprocess, sys, tempfile, time  # noqa: E401
from pathlib import Path

os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from phone_studio import adb, app, pairing  # noqa: E402
from phone_studio.app import GLib, Gtk  # noqa: E402

out, ok, calls, phones = Path(sys.argv[1]), [], [], []
app.DEFAULTS["folder"] = str(out)
adb.devices_named = lambda: []
adb.connect = lambda address: calls.append("connect") or address


def fake_pair(address, code):
    calls.append(code)
    if code == "999999":
        raise adb.AdbError("The phone did not accept that code.")


adb.pair = fake_pair
a = app.App()
a.set_application_id("io.github.phonestudio.check" + str(os.getpid()))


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


def announce(name, kind, port):
    phones.append(subprocess.Popen(["avahi-publish", "-s", name, kind, str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))


def until(test, seconds=20):
    end = time.time() + seconds
    while time.time() < end and not test():
        yield .1


def script():
    yield 2.5
    w = a.get_active_window()
    w.pair_dialog()
    yield 1.2
    d = w.get_visible_dialog()
    shoot(w, "pair-qr.png")
    read = subprocess.run(["zbarimg", "-q", "--raw", str(out / "pair-qr.png")], capture_output=True, text=True).stdout.strip()
    check("a scanner can read the code from the window", read == d.job.qr_text)
    first = d.job
    d.show_code()
    yield .6
    shoot(w, "pair-code.png")
    check("switching to the code stops the scan", first.cancelled)
    announce("adbME", pairing.PAIRING, 41001)
    announce("adbME", pairing.CONNECT, 41002)
    d.code.set_text("999999")
    d.send_code()
    yield from until(lambda: d.code_error.get_visible())
    check("a wrong code can be tried again: " + d.code_error.get_label(), d.stack.get_visible_child_name() == "code")
    d.restart()
    yield .5
    check("a new QR code each time", d.job.qr_text != first.qr_text)
    job = d.job
    announce(job.name, pairing.PAIRING, 41003)
    yield from until(lambda: w.get_visible_dialog() is None)
    yield .3
    check("scanned, paired, connected and closed", w.get_visible_dialog() is None and calls[-2:] == [job.password, "connect"] and w.cfg["wifi"].endswith(":41002"))
    print("ALL OK" if all(ok) else "PROBLEMS")
    w.close()
    yield .5
    a.quit()


def step(g):
    try:
        GLib.timeout_add(max(1, int(next(g) * 1000)), step, g)
    except StopIteration:
        pass
    except Exception:
        import traceback
        traceback.print_exc()
        a.quit()
    return False


a.connect("activate", lambda *_: (a.hold(), step(script())))
a.run(None)
for p in phones:
    p.terminate()
