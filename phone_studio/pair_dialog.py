"""The window that shows a QR code for the phone to scan, or takes its six digit code."""
import threading

import segno
from gi.repository import Adw, Gdk, GLib, Graphene, Gsk, Gtk

from .pairing import Cancelled, Pairing


class QrCode(Gtk.Widget):
    def __init__(self, text, size=248):
        super().__init__(halign=Gtk.Align.CENTER, width_request=size, height_request=size, css_classes=["qr"])
        rows = [bytes(v for dark in row for v in ((0, 0, 0) if dark else (255, 255, 255))) for row in segno.make(text, error="l", micro=False).matrix_iter(border=2)]
        self.n = len(rows)
        self.texture = Gdk.MemoryTexture.new(self.n, self.n, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(b"".join(rows)), self.n * 3)

    def do_snapshot(self, snap):
        w, h = self.get_width(), self.get_height()
        side = int(min(w, h) / self.n) * self.n  # whole pixels keep the edges sharp for the scanner
        snap.append_scaled_texture(self.texture, Gsk.ScalingFilter.NEAREST, Graphene.Rect().init((w - side) // 2, (h - side) // 2, side, side))


def text(words, *classes, **kw):
    return Gtk.Label(label=words, css_classes=list(classes), wrap=True, **kw)


def steps(*lines):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    for i, words in enumerate(lines, 1):
        row = Gtk.Box(spacing=12)
        row.append(Gtk.Label(label=str(i), css_classes=["step"], valign=Gtk.Align.START))
        row.append(Gtk.Label(label=words, use_markup=True, wrap=True, xalign=0, hexpand=True))
        box.append(row)
    return box


class PairDialog(Adw.Dialog):
    def __init__(self, done):
        super().__init__(title="Connect your phone", content_width=430)
        self.done, self.job, self.open = done, Pairing(), True
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=False, interpolate_size=True)
        self.stack.add_named(self.qr_page(), "qr")
        self.stack.add_named(self.code_page(), "code")
        self.busy_text = text("Connecting...", "h1", justify=Gtk.Justification.CENTER)
        self.stack.add_named(self.page(Adw.Spinner(width_request=54, height_request=54, margin_top=50), self.busy_text,
                                       text("Keep the phone unlocked. This takes a few seconds.", "soft", margin_bottom=50)), "busy")
        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self.connect("closed", self.closed)
        self.scan()

    def page(self, *children):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=4, margin_bottom=24, margin_start=28, margin_end=28)
        for c in children:
            box.append(c)
        return box

    def qr_page(self):
        other = Gtk.Button(label="Type a code instead", css_classes=["flat"], halign=Gtk.Align.CENTER)
        other.connect("clicked", lambda *_: self.show_code())
        self.qr_error = text("", "error", visible=False, justify=Gtk.Justification.CENTER)
        return self.page(QrCode(self.job.qr_text), self.qr_error,
                         steps("On the phone, open <b>Settings</b>, then <b>Developer options</b>",
                               "Open <b>Wireless debugging</b> and turn it on",
                               "Tap <b>Pair device with QR code</b> and point it here"),
                         text("Use the scanner on that page. The normal camera app won't work. Both devices need the same Wi-Fi.", "soft", "caption", xalign=0), other)

    def code_page(self):
        self.code = Gtk.Entry(css_classes=["code"], max_length=7, input_purpose=Gtk.InputPurpose.DIGITS, xalign=.5, placeholder_text="000000")
        self.code.connect("activate", lambda *_: self.send_code())
        self.address = Adw.EntryRow(title="Address under the code")
        more = Gtk.Expander(label="Phone not found?")
        group = Adw.PreferencesGroup(margin_top=8)
        group.add(self.address)
        more.set_child(group)
        self.code_error = text("", "error", visible=False, justify=Gtk.Justification.CENTER)
        go = Gtk.Button(label="Connect", css_classes=["suggested-action", "pill"], halign=Gtk.Align.CENTER)
        go.connect("clicked", lambda *_: self.send_code())
        back = Gtk.Button(label="Scan a QR code instead", css_classes=["flat"], halign=Gtk.Align.CENTER)
        back.connect("clicked", lambda *_: self.restart())
        return self.page(steps("On the phone, open <b>Developer options</b>, then <b>Wireless debugging</b>",
                               "Tap <b>Pair device with pairing code</b>", "Type the 6 digits here"),
                         self.code, self.code_error, more, go, back)

    # ---------- work ----------
    def run(self, work, page, label):
        job = self.job

        def go():
            try:
                address = work()
            except Cancelled:
                return
            except Exception as e:
                GLib.idle_add(lambda text=str(e): self.failed(job, page, label, text) and False)
            else:
                GLib.idle_add(lambda: self.finished(job, address) and False)
        threading.Thread(target=go, daemon=True).start()

    def scan(self):
        job = self.job
        self.run(lambda: job.wait_for_scan(lambda: GLib.idle_add(lambda: job is self.job and self.stack.set_visible_child_name("busy"))), "qr", self.qr_error)

    def restart(self):
        self.job.cancel()
        self.job = Pairing()
        old = self.stack.get_child_by_name("qr")
        self.stack.remove(old)
        self.stack.add_named(self.qr_page(), "qr")
        self.stack.set_visible_child_name("qr")
        self.scan()

    def show_code(self):
        self.job.cancel()
        self.job = Pairing()
        self.code_error.set_visible(False)
        self.stack.set_visible_child_name("code")
        self.code.grab_focus()

    def send_code(self):
        job, code, address = self.job, self.code.get_text(), self.address.get_text()
        self.stack.set_visible_child_name("busy")
        self.run(lambda: job.use_code(code, address), "code", self.code_error)

    def failed(self, job, page, _label, words):
        if job is not self.job or not self.open:
            return
        if page == "qr":
            self.restart()  # a fresh code, because each one works once
        label = self.qr_error if page == "qr" else self.code_error
        label.set_label(words)
        label.set_visible(True)
        self.stack.set_visible_child_name(page)

    def finished(self, job, address):
        if job is self.job and self.open:
            self.close()
            self.done(address)

    def closed(self, *_):
        self.open = False
        self.job.cancel()
