"""The Phone Studio window."""
import dataclasses
import json
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import adb, backdrop, mixer, pairing, phone, recorder  # noqa: E402
from .backgrounds_menu import BackgroundsMenu  # noqa: E402
from .pair_dialog import PairDialog  # noqa: E402
from .preview import Preview  # noqa: E402
from .screen import ScreenShare  # noqa: E402
from .shortcuts import Shortcuts  # noqa: E402
from .studio import LAPTOP, NONE, PHONE, Studio  # noqa: E402
from .tray import Tray  # noqa: E402
from .widgets import FaceHandle, Wave, describe, pool  # noqa: E402

APP_ID = "io.github.phonestudio"
CONFIG = Path(GLib.get_user_config_dir()) / "phone-studio" / "settings.json"
DEFAULTS = {"folder": str(Path.home() / "Videos" / "Phone Studio"), "camera": "0", "mic": PHONE, "size": 1, "turn": 0,
            "countdown": 0, "mirror": False, "shift": 90, "mode": "video", "panel": False, "look": {}, "adjust": False, "wifi": "", "autocopy": True, "pictures": []}
SIZES = [("720p", "1280x720"), ("1080p", "1920x1080"), ("1440p", "2560x1440")]
TURNS = [("Sideways (YouTube)", 0), ("Upright (Reels, Shorts)", 90), ("Sideways, flipped", 180), ("Upright, flipped", 270)]
COUNTS = [0, 3, 5, 10]
MICS = [(PHONE, "Phone mic"), (LAPTOP, "Laptop mic"), (NONE, "No sound")]
MEDIA = {".mp4", ".m4a", ".mkv", ".jpg", ".jpeg", ".heic", ".mov", ".png", ".dng"}


def human(n):
    for unit in ("B", "KB", "MB"):
        if n < 1000:
            return f"{n:.0f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"


def clock(sec):
    s = int(sec)
    return f"{s // 3600:02}:{s // 60 % 60:02}:{s % 60:02}"


def background(work, done=None, failed=None):
    """Run work() off the main thread, then done(result) or failed(text) on it."""
    def go():
        try:
            r = work()
        except Exception as e:  # shown to the user, not swallowed
            text = str(e) or type(e).__name__
            GLib.idle_add(lambda: failed(text) and False if failed else False)
        else:
            GLib.idle_add(lambda: done(r) and False if done else False)
    threading.Thread(target=go, daemon=True).start()


def button(icon, tip, action, *classes):
    b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER, css_classes=list(classes))
    b.connect("clicked", lambda *_: action())
    return b


def label(text, *classes, **kw):
    return Gtk.Label(label=text, css_classes=list(classes), **kw)


def column(*children, spacing=12, **kw):
    b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, **kw)
    for c in children:
        b.append(c)
    return b


def line(*children, spacing=10, **kw):
    b = Gtk.Box(spacing=spacing, **kw)
    for c in children:
        b.append(c)
    return b


def hero(icon, *classes):
    return Gtk.Image(icon_name=icon, pixel_size=48, halign=Gtk.Align.CENTER, css_classes=["hero", *classes])


def pill(text, action):
    b = Gtk.Button(label=text, halign=Gtk.Align.CENTER, css_classes=["suggested-action", "cta"])
    b.connect("clicked", lambda *_: action())
    return b


class Window(Adw.ApplicationWindow):
    starting = saving = False

    def __init__(self, app):
        super().__init__(application=app, title="Phone Studio", default_width=1120, default_height=700, width_request=860, height_request=520)
        self.cfg = dict(DEFAULTS)
        try:
            self.cfg.update(json.loads(CONFIG.read_text()))
        except (OSError, ValueError):
            pass
        if self.cfg["camera"] == NONE:
            self.cfg.update(camera="0", mode="voice")
        self.devices, self.cams, self.busy, self.counting = [], [], False, 0
        self.cams_for = None
        self.inhibit = 0
        self.level = -80.0
        self.known, self.copying, self.mirror_proc = None, False, None
        try:
            self.look = mixer.Look(**self.cfg["look"])
        except TypeError:
            self.look = mixer.Look()
        self.zoom, self.torch, self.zoomed_at = 1.0, False, 0
        self.message = None
        self.share = ScreenShare(lambda: self.source_died("Screen sharing stopped."))
        self.preview = Preview(lambda v: setattr(self, "level", v))
        self.studio = Studio(self.preview, lambda t: GLib.idle_add(self.source_died, t))
        self.shortcuts, self.from_afar = None, False
        self.tray = Tray(self.tray_chosen)
        self.build()
        self.preview.mirror(self.cfg["mirror"])
        self.got_cameras([])
        self.update()
        GLib.timeout_add(60, self.tick)
        GLib.timeout_add_seconds(3, self.poll_devices)
        self.poll_devices()
        self.connect("close-request", self.closing)
        self.connect("notify::is-active", lambda *_: self.is_active() and self.came_back())
        if app.get_application_id() == APP_ID:  # the checks in tests/ run under other names and must not ask for keys
            self.shortcuts = Shortcuts(APP_ID, self.pressed_afar, self.update)
        background(lambda: recorder.recover(self.folder) if self.folder.exists() else [],
                   lambda r: r and self.toast(f"Rescued {len(r)} unfinished recording(s)"))
        if self.cfg["wifi"]:
            background(lambda: pairing.reconnect(self.cfg["wifi"]), lambda a: self.save(wifi=a))

    @property
    def folder(self):
        return Path(self.cfg["folder"])

    @property
    def voice(self):
        return self.cfg["mode"] == "voice"

    @property
    def screen_mode(self):
        return self.cfg["mode"] == "screen"

    @property
    def camera(self):
        return NONE if self.voice else self.cfg["camera"]

    @property
    def mic(self):
        if self.voice and self.cfg["mic"] == NONE:
            return PHONE if self.device and self.device.state == "device" else LAPTOP
        return self.cfg["mic"]

    def save(self, **kw):
        self.cfg.update(kw)
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(self.cfg, indent=1))

    # ---------- layout ----------
    def build(self):
        self.stack = Adw.ViewStack()
        self.stack.add_titled_with_icon(self.record_page(), "record", "Camera", "camera-video-symbolic")
        self.stack.add_titled_with_icon(self.phone_page(), "phone", "Phone App", "phone-symbolic")
        self.stack.add_titled_with_icon(self.library_page(), "library", "Library", "folder-videos-symbolic")
        self.stack.connect("notify::visible-child", lambda *_: self.message and self.message.dismiss())
        self.stack.connect("notify::visible-child-name", lambda *_: (self.fill_library(), self.update()))
        self.dot = Gtk.Box(valign=Gtk.Align.CENTER, css_classes=["dot"])
        self.chip_text = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, max_width_chars=26)
        chip = Gtk.Button(child=line(self.dot, self.chip_text, spacing=8), css_classes=["chip"], valign=Gtk.Align.CENTER, tooltip_text="Phone connection")
        chip.connect("clicked", lambda *_: (self.stack.set_visible_child_name("record"), self.panel.set_show_sidebar(True)))
        self.gear = Gtk.ToggleButton(icon_name="sidebar-show-right-symbolic", tooltip_text="Settings", active=self.cfg["panel"])
        self.gear.bind_property("active", self.panel, "show-sidebar", 1 | 2)
        self.gear.connect("notify::active", lambda b, _: self.save(panel=b.get_active()))
        head = Adw.HeaderBar(title_widget=Adw.InlineViewSwitcher(stack=self.stack, display_mode=Adw.InlineViewSwitcherDisplayMode.LABELS))
        head.pack_start(chip)
        head.pack_end(self.gear)
        view = Adw.ToolbarView(content=self.stack, extend_content_to_top_edge=True)
        view.add_top_bar(head)
        self.toasts = Adw.ToastOverlay(child=view)
        self.set_content(self.toasts)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.key)
        self.add_controller(keys)

    def combo(self, title, labels, selected, changed, subtitle=""):
        row = Adw.ComboRow(title=title, subtitle=subtitle, model=Gtk.StringList.new(labels), selected=selected)
        row.connect("notify::selected", lambda r, _: self.busy or changed(r.get_selected()))
        return row

    def record_page(self):
        center = dict(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        # what fills the window: off, picture, or voice
        self.off_icon = hero("camera-video-symbolic")
        self.off_title = label("", "h1")
        self.off_text = label("", "soft")
        self.on_btn = pill("Turn On", self.toggle_power)
        self.big_time = label("00:00:00", "big-timer")
        self.big_wave = Wave(620, 150, bar=4, gap=4)
        self.stage = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, css_classes=["stage"], hexpand=True, vexpand=True)
        self.stage.add_named(column(self.off_icon, self.off_title, self.off_text, self.on_btn, margin_bottom=110, **center), "off")
        self.handle = FaceHandle(lambda: mixer.box(self.look, self.studio.mixer.aspect if self.studio.mixer else 16 / 9), self.face_moved, self.face_dropped)
        self.picture = Gtk.Picture(paintable=self.preview.paintable, content_fit=Gtk.ContentFit.CONTAIN)
        live = Gtk.Overlay(child=self.picture)
        live.add_overlay(self.handle)
        self.live_view = live
        self.stage.add_named(live, "picture")
        self.stage.add_named(column(self.big_time, self.big_wave, spacing=28, margin_bottom=110, **center), "voice")
        over = Gtk.Overlay(child=self.stage)
        over.add_overlay(Gtk.Box(css_classes=["scrim"], valign=Gtk.Align.START, can_target=False))
        self.flash = Gtk.Revealer(child=Gtk.Box(css_classes=["flash"], hexpand=True, vexpand=True), transition_type=Gtk.RevealerTransitionType.CROSSFADE, transition_duration=140, can_target=False)
        over.add_overlay(self.flash)
        self.count = label("", "count", visible=False, can_target=False, margin_bottom=80, **center)
        over.add_overlay(self.count)
        self.time = label("00:00:00", "timer", halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=58, visible=False)
        over.add_overlay(self.time)

        # floating controls
        modes = Gtk.Box(css_classes=["modes"], halign=Gtk.Align.CENTER)
        self.mode_btns, first = {}, None
        for key, text in (("video", "Video"), ("photo", "Photo"), ("screen", "Screen"), ("voice", "Voice")):
            b = Gtk.ToggleButton(label=text, group=first, active=self.cfg["mode"] == key)
            first = first or b
            b.connect("toggled", lambda b, k=key: b.get_active() and self.set_mode(k))
            self.mode_btns[key] = b
            modes.append(b)
        self.modes = modes
        self.cam_drop = Gtk.DropDown(tooltip_text="Camera", valign=Gtk.Align.CENTER)
        self.cam_drop.connect("notify::selected", lambda d, _: self.busy or self.changed(camera=self.cams[d.get_selected()][0]))
        self.mic_drop = Gtk.DropDown(model=Gtk.StringList.new([n for _, n in MICS]), selected=[m for m, _ in MICS].index(self.cfg["mic"]), tooltip_text="Microphone", valign=Gtk.Align.CENTER)
        self.mic_drop.connect("notify::selected", lambda d, _: self.busy or self.changed(mic=MICS[d.get_selected()][0]))
        self.hold = button("media-playback-pause-symbolic", "Pause", self.pause_clicked, "round")
        self.shutter = Gtk.Button(child=Gtk.Box(css_classes=["core"], **center), css_classes=["shutter"], valign=Gtk.Align.CENTER)
        self.shutter.connect("clicked", lambda *_: self.shutter_clicked())
        self.shot = button("camera-photo-symbolic", "Take a photo (P)", self.photo, "round")
        self.wave = Wave(72, 30, color="#30d158")
        self.tune = Gtk.MenuButton(icon_name="emblem-system-symbolic", tooltip_text="Zoom, light and picture settings", direction=Gtk.ArrowType.UP, valign=Gtk.Align.CENTER, popover=self.tune_popover())
        self.tune.get_first_child().add_css_class("round")
        self.backs = BackgroundsMenu(self)
        self.back_btn = Gtk.MenuButton(icon_name="avatar-default-symbolic", tooltip_text="Background", direction=Gtk.ArrowType.UP, valign=Gtk.Align.CENTER, popover=self.backs)
        self.back_btn.get_first_child().add_css_class("round")
        self.power = button("system-shutdown-symbolic", "Turn the camera and mic off", self.toggle_power, "round")
        left = line(self.cam_drop, self.mic_drop, spacing=8, valign=Gtk.Align.CENTER)
        right = line(self.wave, self.back_btn, self.tune, self.power, spacing=10, valign=Gtk.Align.CENTER)
        dock = Gtk.CenterBox(start_widget=left, center_widget=line(self.hold, self.shutter, self.shot, spacing=16, margin_start=20, margin_end=20), end_widget=right, css_classes=["dock"])
        clamp = Adw.Clamp(child=dock, maximum_size=860, tightening_threshold=860)
        over.add_overlay(column(modes, clamp, valign=Gtk.Align.END, margin_bottom=20, margin_start=16, margin_end=16))
        self.panel = Adw.OverlaySplitView(content=over, sidebar=self.settings(), sidebar_position=Gtk.PackType.END, show_sidebar=self.cfg["panel"], min_sidebar_width=340, max_sidebar_width=360)
        return self.panel

    def slider(self, low, high, value, changed, marks=(), step=.05):
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
        s.set_hexpand(True)
        s.set_value(value)
        for m in marks:
            s.add_mark(m, Gtk.PositionType.BOTTOM, None)
        s.connect("value-changed", lambda s: self.busy or changed(s.get_value()))
        return s

    def tune_popover(self):
        def row(name, widget):
            return line(label(name, xalign=0, width_chars=10), widget, spacing=12)
        self.zoom_scale = self.slider(1, 8, 1, self.set_zoom, step=.1)
        self.zoom_scale.set_draw_value(True)
        self.zoom_scale.set_value_pos(Gtk.PositionType.RIGHT)
        self.zoom_scale.set_format_value_func(lambda _s, v: f"{v:.1f}x")
        self.torch_sw = Gtk.Switch(halign=Gtk.Align.END, hexpand=True)
        self.torch_sw.connect("notify::active", lambda s, _: self.busy or self.set_torch(s.get_active()))
        self.zoom_row, self.torch_row = row("Zoom", self.zoom_scale), row("Phone light", self.torch_sw)

        self.adjust_sw = Gtk.Switch(halign=Gtk.Align.END, hexpand=True, active=self.cfg["adjust"])
        self.adjust_sw.connect("notify::active", lambda s, _: self.busy or self.changed(adjust=s.get_active()))
        self.adjust_row = row("Adjust colours", self.adjust_sw)
        self.colour = {k: self.slider(-1, 1, getattr(self.look, k), lambda v, k=k: self.set_look(**{k: v}), marks=(0,)) for k in ("bright", "contrast", "warm")}
        reset = Gtk.Button(label="Reset colours", css_classes=["flat"])
        reset.connect("clicked", lambda *_: [s.set_value(0) for s in self.colour.values()])
        self.colour_box = column(row("Brightness", self.colour["bright"]), row("Contrast", self.colour["contrast"]), row("Warmth", self.colour["warm"]), reset, spacing=4)

        self.face_sw = Gtk.Switch(halign=Gtk.Align.END, hexpand=True, active=self.look.face)
        self.face_sw.connect("notify::active", lambda s, _: (self.set_look(face=s.get_active()), self.handle.set_visible(s.get_active())))
        shapes, first = Gtk.Box(css_classes=["linked", "shapes"], halign=Gtk.Align.END, hexpand=True), None
        for key, text in (("rounded", "Rounded"), ("circle", "Circle"), ("square", "Square")):
            b = Gtk.ToggleButton(label=text, group=first, active=self.look.shape == key)
            first = first or b
            b.connect("toggled", lambda b, k=key: b.get_active() and self.set_look(shape=k))
            shapes.append(b)
        corners = Gtk.Box(css_classes=["linked", "shapes"], halign=Gtk.Align.END, hexpand=True)
        for text, tip, x, y in (("\u2196", "Top left", 0, 0), ("\u2197", "Top right", 1, 0), ("\u2199", "Bottom left", 0, 1), ("\u2198", "Bottom right", 1, 1)):
            b = Gtk.Button(label=text, tooltip_text=tip)
            b.connect("clicked", lambda *_, x=x, y=y: self.set_look(x=x, y=y))
            corners.append(b)
        again = Gtk.Button(label="Share something else...", css_classes=["flat"])
        again.connect("clicked", lambda *_: (self.tune.popdown(), self.share.close(), self.turn_on()))
        self.again = again
        self.face_box = column(label("My face", "heading", xalign=0), row("Show", self.face_sw), row("Size", self.slider(.12, .5, self.look.size, lambda v: self.set_look(size=v), step=.01)),
                               row("Shape", shapes), row("Corner", corners), again, spacing=8)
        return Gtk.Popover(child=column(self.zoom_row, self.torch_row, self.adjust_row, self.colour_box, self.face_box, spacing=10, css_classes=["tune"], width_request=330))

    # ---------- changes while live ----------
    def set_look(self, **kw):
        for k, v in kw.items():
            setattr(self.look, k, v)
        if self.studio.mixer:
            self.studio.mixer.apply()
        self.handle.queue_draw()
        self.save(look=dataclasses.asdict(dataclasses.replace(self.look, zoom=1.0)))

    def set_back(self, back):
        """Put something else behind the person. While recording this works only if a background was already on."""
        problem = back != backdrop.NONE and backdrop.missing()
        cut = bool(self.studio.mixer and self.studio.mixer.cut)
        if not problem and self.studio.recording and not cut and self.camera != NONE:
            problem = "Stop the recording first, then choose a background"
        if problem:
            self.toast(problem)
            return False
        self.set_look(back=back)
        if self.studio.live and not self.starting and not self.studio.recording and cut != backdrop.wanted(back, self.screen_mode):
            self.turn_on()
        self.update()
        return True

    def set_zoom(self, z):
        self.zoom, self.zoomed_at = z, time.monotonic()
        if self.studio.phone:
            self.studio.phone.set_zoom(z)
        elif self.camera == LAPTOP:
            self.set_look(zoom=z)

    def set_torch(self, on):
        self.torch = on
        if self.studio.phone:
            self.studio.phone.set_torch(on)

    def face_moved(self, x, y):
        _, _, w, h = mixer.box(self.look, self.studio.mixer.aspect if self.studio.mixer else 16 / 9)
        m = mixer.MARGIN * mixer.WIDTH
        fx = (x - m) / max(1, mixer.WIDTH - w - 2 * m)
        fy = (y - m) / max(1, mixer.HEIGHT - h - 2 * m)
        self.look.x, self.look.y = min(max(fx, 0), 1), min(max(fy, 0), 1)
        if self.studio.mixer:
            self.studio.mixer.apply()

    def face_dropped(self):
        near = lambda v: 0.0 if v < .06 else 1.0 if v > .94 else v  # noqa: E731  snap to the edges
        self.set_look(x=near(self.look.x), y=near(self.look.y))

    def settings(self):
        g = Adw.PreferencesGroup(title="Phone")
        self.dev_row = self.combo("Connection", ["Looking..."], 0, lambda i: self.device_changed())
        g.add(self.dev_row)
        self.wifi_row = Adw.ActionRow(title="Wi-Fi")
        self.wifi_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self.wifi_btn.connect("clicked", lambda *_: self.toggle_wifi())
        self.wifi_row.add_suffix(self.wifi_btn)
        g.add(self.wifi_row)
        pair = Adw.ActionRow(title="Pair with a QR code", subtitle="No cable needed", activatable=True)
        pair.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        pair.connect("activated", lambda *_: self.pair_dialog())
        g.add(pair)
        self.setup = Adw.PreferencesGroup(title="Phone picture")
        self.setup.add(self.combo("Quality", [s[0] for s in SIZES], min(self.cfg["size"], 2), lambda i: self.changed(size=i)))
        self.setup.add(self.combo("Position", [t[0] for t in TURNS], self.cfg["turn"], lambda i: self.changed(turn=i)))
        opts = Adw.PreferencesGroup(title="Recording")
        self.name = Adw.EntryRow(title="File name (optional)")
        opts.add(self.name)
        opts.add(self.combo("Countdown", ["Off", "3 seconds", "5 seconds", "10 seconds"], self.cfg["countdown"], lambda i: self.save(countdown=i)))
        mirror = Adw.SwitchRow(title="Mirror preview", subtitle="The saved video is not mirrored", active=self.cfg["mirror"])
        mirror.connect("notify::active", lambda r, _: (self.save(mirror=r.get_active()), self.preview.mirror(r.get_active())))
        opts.add(mirror)
        self.shift_row = Adw.SpinRow.new_with_range(-500, 500, 10)
        self.shift_row.set_title("Sound delay (ms)")
        self.shift_row.set_subtitle("For phone camera with laptop mic")
        self.shift_row.set_value(self.cfg["shift"])
        self.shift_row.connect("notify::value", lambda r, _: self.save(shift=int(r.get_value())))
        opts.add(self.shift_row)
        self.folder_row = Adw.ActionRow(title="Save to", subtitle=self.short_folder())
        self.folder_row.add_suffix(button("folder-open-symbolic", "Choose folder", self.choose_folder, "flat"))
        opts.add(self.folder_row)
        box = column(g, self.setup, opts, spacing=22, margin_top=60, margin_bottom=20, margin_start=16, margin_end=16)
        return Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER)

    def phone_page(self):
        tiles = Gtk.Box(spacing=12, homogeneous=True)
        for icon, title, text in (("camera-photo-symbolic", "Every mode", "Portrait, Night, Pro, zoom and flash"),
                                  ("input-mouse-symbolic", "Use your mouse", "Left Alt gives the mouse back to the laptop"),
                                  ("folder-download-symbolic", "Copies itself", "New photos and videos arrive in your library")):
            tiles.append(column(Gtk.Image(icon_name=icon, pixel_size=22, halign=Gtk.Align.START, css_classes=["accent"]), label(title, "heading", xalign=0),
                                label(text, "soft", xalign=0, wrap=True), spacing=6, css_classes=["tile"]))
        g = Adw.PreferencesGroup()
        self.auto = Adw.SwitchRow(title="Copy new files automatically", subtitle="While the phone window is open", active=self.cfg["autocopy"])
        self.auto.connect("notify::active", lambda r, _: self.save(autocopy=r.get_active()))
        g.add(self.auto)
        old = Adw.ActionRow(title="Copy older files from the phone", subtitle="Nothing is deleted from the phone", activatable=True)
        old.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
        old.connect("activated", lambda *_: self.copy_dialog())
        g.add(old)
        body = column(hero("phone-symbolic"), label("Your phone's own camera, on this screen", "h1"),
                      label("Unlock the phone, then open its camera here. It records on the phone in full quality.", "soft", wrap=True, justify=Gtk.Justification.CENTER),
                      pill("Open Phone Camera", self.open_phone_camera), tiles, g, spacing=18, valign=Gtk.Align.CENTER, margin_top=64, margin_bottom=24, margin_start=20, margin_end=20)
        return Gtk.ScrolledWindow(child=Adw.Clamp(child=body, maximum_size=680))

    def library_page(self):
        self.lib_count = label("", "soft", xalign=0)
        top = line(column(label("Library", "h1", xalign=0), self.lib_count, spacing=2, hexpand=True), button("folder-open-symbolic", "Open folder", lambda: self.open_path(self.folder), "round"))
        self.lib = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=18, row_spacing=20, min_children_per_line=2, max_children_per_line=6, valign=Gtk.Align.START)
        self.lib_stack = Gtk.Stack(vexpand=True)
        self.lib_stack.add_named(Adw.StatusPage(icon_name="folder-videos-symbolic", title="Nothing here yet", description="Your videos, photos and voice recordings will show up here."), "empty")
        self.lib_stack.add_named(self.lib, "grid")
        return Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=column(top, self.lib_stack, spacing=20, margin_top=66, margin_bottom=28, margin_start=32, margin_end=32))

    # ---------- helpers ----------
    def toast(self, text):
        if self.message:
            self.message.dismiss()  # a new message replaces the old one
        self.message = t = Adw.Toast(title=text, use_markup=False, timeout=4)
        t.connect("dismissed", lambda t: self.message is t and setattr(self, "message", None))
        # on the Camera page, stay above the bar so the red button is never covered
        (self.toasts.add_css_class if self.stack.get_visible_child_name() == "record" else self.toasts.remove_css_class)("above-bar")
        self.toasts.add_toast(t)
        self.tell(text)

    def short_folder(self):
        return GLib.markup_escape_text(self.cfg["folder"].replace(str(Path.home()), "~"))

    def open_path(self, path):
        path.exists() or path.mkdir(parents=True)
        Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)

    def choose_folder(self):
        def done(d, res):
            try:
                self.save(folder=d.select_folder_finish(res).get_path())
            except GLib.Error:
                return
            self.folder_row.set_subtitle(self.short_folder())
        Gtk.FileDialog(title="Save recordings to").select_folder(self, None, done)

    def new_name(self):
        typed = re.sub(r'[/\\:*?"<>|\x00-\x1f]', " ", self.name.get_text()).strip(" .")[:120]
        return typed or datetime.now().strftime("%Y-%m-%d %H.%M.%S")

    @property
    def device(self):
        i = self.dev_row.get_selected()
        return self.devices[i] if i < len(self.devices) else None

    # ---------- phone connection ----------
    def poll_devices(self):
        def done(found):
            if found != self.devices:
                old = self.device
                self.devices = found
                labels = [d.label if d.state == "device" else f"{d.label}: tap Allow on the phone" for d in found] or ["No phone found"]
                self.busy = True
                self.dev_row.set_model(Gtk.StringList.new(labels))
                self.dev_row.set_selected(found.index(old) if old in found else 0)
                self.busy = False
                self.device_changed(quiet=True)
        background(adb.devices_named, done, lambda t: self.wifi_row.set_subtitle(GLib.markup_escape_text(t)))
        return True

    def device_changed(self, quiet=False):
        d = self.device
        if d and d.state == "device" and d.serial != self.cams_for and not self.studio.live:
            self.cams_for = d.serial
            background(lambda: phone.cameras(d.serial), self.got_cameras, lambda t: setattr(self, "cams_for", None))
        elif not self.cams:
            self.got_cameras([])
        if not quiet and self.studio.live:
            self.turn_on()
        self.update()

    def got_cameras(self, cams):
        self.cams = [(c, n) for c, n in (cams or [("0", "Back camera"), ("1", "Front camera")])] + [(LAPTOP, "Laptop camera")]
        ids = [c for c, _ in self.cams]
        self.busy = True
        self.cam_drop.set_model(Gtk.StringList.new([n for _, n in self.cams]))
        self.cam_drop.set_selected(ids.index(self.cfg["camera"]) if self.cfg["camera"] in ids else 0)
        self.busy = False

    def toggle_wifi(self):
        d = self.device
        if self.studio.recording:
            return self.toast("Stop the recording first")
        if not d or d.state != "device":
            if self.cfg["wifi"]:
                self.wifi_btn.set_sensitive(False)
                return background(lambda: pairing.reconnect(self.cfg["wifi"]), self.wifi_done, self.wifi_failed)
            return self.pair_dialog()
        self.studio.turn_off()
        self.wifi_btn.set_sensitive(False)
        if d.wifi:
            background(lambda: adb.disable_wifi(d.serial), lambda _: (self.save(wifi=""), self.toast("Wi-Fi access is off" if d.serial.endswith(f":{adb.WIFI_PORT}") else "Disconnected. You can also turn off Wireless debugging on the phone."), self.wifi_reset()), self.wifi_failed)
        else:
            self.toast("Connecting over Wi-Fi...")
            background(lambda: adb.enable_wifi(d.serial), self.wifi_done, self.wifi_failed)

    def wifi_done(self, address):
        self.save(wifi=address)
        self.toast("Wi-Fi is ready. You can unplug the cable and pick the Wi-Fi connection.")
        self.wifi_reset()

    def wifi_failed(self, text):
        self.toast(text)
        self.wifi_reset()

    def wifi_reset(self):
        self.wifi_btn.set_sensitive(True)
        self.poll_devices()
        self.update()

    def pair_dialog(self):
        if self.studio.recording:
            return self.toast("Stop the recording first")
        background(self.studio.turn_off, lambda _: self.update())  # the phone needs its camera to scan
        PairDialog(self.paired).present(self)

    def paired(self, address):
        self.save(wifi=address)
        self.toast("Your phone is connected. No cable needed.")
        self.wifi_reset()

    # ---------- camera ----------
    def set_mode(self, mode):
        if mode != "screen" and self.look.back == backdrop.CLEAR:
            self.set_look(back=backdrop.NONE)
        old, self.cfg["mode"] = self.cfg["mode"], mode
        self.save()
        kind = lambda m: m if m in ("voice", "screen") else "camera"  # noqa: E731
        if self.studio.live and kind(old) != kind(mode):
            self.turn_on() if mode != "screen" or self.share.active else background(self.studio.turn_off, lambda _: self.update())
        self.update()

    def changed(self, **kw):
        self.save(**kw)
        if self.studio.live:
            self.turn_on()
        self.update()

    def toggle_power(self):
        if self.studio.live:
            self.counting = 0
            background(self.studio.turn_off, lambda _: self.update())
        else:
            self.turn_on()

    def turn_on(self, then=None):
        if self.starting or self.saving:
            return
        if self.screen_mode and not self.share.active:
            self.starting = True
            self.update()

            def picked():
                self.starting = False
                self.turn_on(then)

            def refused(text):
                self.starting = False
                background(self.studio.turn_off, lambda _: self.update())
                self.toast(text)
            return self.share.request(picked, refused)
        c, d = self.cfg, self.device
        serial = d.serial if d and d.state == "device" else None
        self.zoom, self.torch = 1.0, False
        self.look.zoom = 1.0
        self.busy = True
        self.zoom_scale.set_range(1, 4 if self.camera == LAPTOP else 8)
        self.zoom_scale.set_value(1)
        self.torch_sw.set_active(False)
        self.busy = False
        want = (self.camera, self.mic, serial, SIZES[min(c["size"], 2)][1], 30, TURNS[c["turn"]][1], self.look)
        screen_mode, adjust = self.screen_mode, c["adjust"]
        self.starting = True
        self.update()

        def done(_):
            self.starting = False
            cut = bool(self.studio.mixer and self.studio.mixer.cut)
            if self.camera != NONE and self.studio.live and cut != backdrop.wanted(self.look.back, self.screen_mode):
                return self.turn_on(then)  # another background was picked while the camera was starting
            self.update()
            if then:
                then()

        def failed(text):
            self.starting = False
            self.update()
            self.toast(text)
        background(lambda: self.studio.turn_on(*want, self.share.source() if screen_mode else None, adjust), done, failed)

    def source_died(self, text):
        self.counting = 0
        if self.studio.recording:
            self.toast(f"{text} What you recorded so far is being saved.")
            self.stop_recording()
        else:
            self.toast(text)
        background(self.studio.turn_off, lambda _: self.update())
        return False

    # ---------- recording ----------
    def pressed_afar(self, name):
        """A global shortcut. It works from any app and on every page of this one."""
        self.from_afar = not self.is_active()
        if name == "pause":
            if self.studio.recording:
                self.pause_clicked()
                self.tell("Paused" if self.studio.recorder.state == recorder.PAUSED else "Recording again")
        elif self.studio.recording:
            self.record_clicked()
        else:
            self.shutter_clicked()

    def tell(self, text):
        """Say it on the desktop too, when the user is in another app and would miss it here."""
        if self.from_afar and not self.is_active() and not (self.screen_mode and self.studio.recording):  # never inside a screen recording
            note = Gio.Notification.new("Phone Studio")
            note.set_body(text)
            self.get_application().send_notification("status", note)

    def tray_chosen(self, name):
        if name != "open":
            return self.pressed_afar(name)
        if self.tray.token:
            self.set_startup_id(self.tray.token)  # presents the window too
            self.tray.token = None
        self.present()

    def came_back(self):
        self.from_afar = False
        self.get_application().withdraw_notification("status")

    def tip(self, text, name):
        key = self.shortcuts and self.shortcuts.keys.get(name)
        return f"{text} ({key})" if key else text

    def key(self, _c, val, _code, mods):
        if isinstance(self.get_focus(), Gtk.Text) or self.stack.get_visible_child_name() != "record" or self.get_visible_dialog():
            return False
        if val == Gdk.KEY_space:
            self.record_clicked() if self.studio.recording else self.shutter_clicked()
        elif val == Gdk.KEY_Escape and (self.studio.recording or self.counting):
            self.record_clicked()
        elif val in (Gdk.KEY_p, Gdk.KEY_P) and not mods & Gdk.ModifierType.CONTROL_MASK:
            self.photo()
        else:
            return False
        return True

    def shutter_clicked(self):
        if self.cfg["mode"] != "photo":
            return self.record_clicked()
        self.photo() if self.studio.live else self.turn_on()

    def record_clicked(self):
        if self.studio.recording:
            return self.stop_recording()
        if self.counting:
            self.counting = 0
            return self.update()
        if self.starting or self.saving:
            return
        if not self.studio.live:
            return self.turn_on(lambda: GLib.timeout_add(1200, lambda: self.studio.live and self.record_clicked() and False))
        n = COUNTS[self.cfg["countdown"]]
        if n:
            self.counting = time.monotonic() + n
        else:
            self.begin()

    def begin(self):
        self.counting = 0
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(self.folder).free < 1e9:
                raise RuntimeError("Less than 1 GB of disk space left. Free some space first.")
            self.studio.record(self.folder, self.new_name(), self.cfg["shift"] if self.camera != LAPTOP else 0)
        except Exception as e:
            self.toast(str(e))
        else:
            self.inhibit = self.get_application().inhibit(self, Gtk.ApplicationInhibitFlags.SUSPEND | Gtk.ApplicationInhibitFlags.IDLE, "Recording")
            self.tell("Recording started")
        self.update()

    def pause_clicked(self):
        r = self.studio.recorder
        if r.state == recorder.PAUSED:
            self.studio.resume()
        elif self.studio.recording:
            self.studio.pause()
        self.update()

    def stop_recording(self, then=None):
        if self.saving:
            return
        self.saving = True
        if self.inhibit:
            self.get_application().uninhibit(self.inhibit)
            self.inhibit = 0

        def finish(text):
            self.saving = False
            self.toast(text)
            self.update()
            if then:
                then()
        background(self.studio.stop, lambda p: finish("Saved " + " and ".join(f.name for f in p) if p else "Nothing was recorded"), finish)
        self.update()

    def photo(self):
        if not self.preview.started:
            return self.toast("Turn the camera on first")
        self.folder.mkdir(parents=True, exist_ok=True)
        path = recorder.free_path(self.folder / f"{self.new_name()}.jpg")
        self.flash.set_reveal_child(True)
        GLib.timeout_add(130, lambda: self.flash.set_reveal_child(False))
        original = path.with_name(f"{path.stem} (original).jpg") if self.studio.mixer and self.studio.mixer.cut and self.look.back != backdrop.NONE else None

        def work():
            self.preview.photo(path)
            if original:
                self.studio.original_photo(recorder.free_path(original))
        background(work, lambda _: self.toast(f"Saved {path.name}" + (" and the original" if original else "")), self.toast)

    # ---------- the phone's own camera app ----------
    def open_phone_camera(self):
        d = self.device
        if not d or d.state != "device":
            return self.toast("Connect your phone first")
        if self.studio.recording:
            return self.toast("Stop the recording first")
        if self.mirror_proc and self.mirror_proc.poll() is None:
            return self.toast("It is already open. Look for the Phone Screen window.")

        def work():
            self.studio.turn_off()  # the phone allows one camera user at a time
            known = adb.camera_names(d.serial)
            adb.run("shell", "am start -a android.media.action.STILL_IMAGE_CAMERA", serial=d.serial)
            p = subprocess.Popen(["scrcpy", "-s", d.serial, "--mouse=uhid", "--keyboard=uhid", "--no-audio", "--max-size=1600",
                                  "--window-title=Phone Screen"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return known, p

        def done(r):
            self.known, self.mirror_proc = r
            self.update()
            GLib.timeout_add_seconds(2, self.watch_phone, d.serial)
        background(work, done, self.toast)

    def watch_phone(self, serial):
        closed = self.mirror_proc.poll() is not None
        if self.cfg["autocopy"] and not self.copying:
            self.copying = True

            def work():
                def new():
                    return {f: size for f, size, _ in adb.camera_files(serial, 40) if f not in self.known}
                first = new()
                if not first:
                    return [], 0
                time.sleep(1)
                again = new()  # same size twice: the phone has finished writing it
                ready = [f for f, size in again.items() if size and first.get(f) == size]
                return self.copy(serial, ready), len(again) - len(ready)

            def done(r):
                self.copying = False
                saved, left = r
                if saved:
                    self.toast(f"Copied {saved[-1].name}" if len(saved) == 1 else f"Copied {len(saved)} files")
                    self.fill_library()
                if closed and left:
                    GLib.timeout_add_seconds(2, self.watch_phone, serial)

            def failed(text):
                self.copying = False
                self.toast(f"Copy failed: {text}")
            background(work, done, failed)
        return not closed

    def copy(self, serial, files):
        self.folder.mkdir(parents=True, exist_ok=True)
        saved = []
        for f in files:
            name = Path(f).name
            tmp = self.folder / f".{name}.copying"
            try:
                adb.pull(serial, f, tmp)
                target = recorder.free_path(self.folder / name)
                tmp.rename(target)
            finally:
                tmp.unlink(missing_ok=True)
            saved.append(target)
            if self.known is not None:
                self.known.add(f)
        return saved

    def copy_dialog(self):
        d = self.device
        if not d or d.state != "device":
            return self.toast("Connect your phone first")

        def show(files):
            dialog = Adw.Dialog(title="Copy from phone", content_width=520, content_height=600)
            group = Adw.PreferencesGroup(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
            checks = []
            for f, size, when in files:
                row = Adw.ActionRow(title=GLib.markup_escape_text(Path(f).name), subtitle=f"{datetime.fromtimestamp(when):%d %b %Y, %H:%M}  ·  {human(size)}")
                c = Gtk.CheckButton(valign=Gtk.Align.CENTER)
                row.add_prefix(c)
                row.set_activatable_widget(c)
                group.add(row)
                checks.append((c, f))
            go = Gtk.Button(label="Copy", css_classes=["suggested-action"])

            def start(*_):
                pick = [f for c, f in checks if c.get_active()]
                dialog.close()
                if pick:
                    self.toast(f"Copying {len(pick)} file(s)...")
                    background(lambda: self.copy(d.serial, pick), lambda s: (self.toast(f"Copied {len(s)} file(s)"), self.fill_library()), self.toast)
            go.connect("clicked", start)
            head = Adw.HeaderBar()
            head.pack_start(go)
            view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=group))
            view.add_top_bar(head)
            dialog.set_child(view)
            dialog.present(self)
        background(lambda: adb.camera_files(d.serial), show, self.toast)

    # ---------- library ----------
    def fill_library(self):
        if self.stack.get_visible_child_name() != "library":
            return
        self.lib.remove_all()
        files = [f for f in self.folder.glob("*") if f.suffix.lower() in MEDIA and not f.name.startswith(".")] if self.folder.exists() else []
        files.sort(key=lambda f: -f.stat().st_mtime)
        self.lib_count.set_label(f"{len(files)} item{'' if len(files) == 1 else 's'}  ·  {human(sum(f.stat().st_size for f in files))}" if files else "")
        self.lib_stack.set_visible_child_name("grid" if files else "empty")
        for f in files[:200]:
            self.lib.append(self.card(f))

    def card(self, f):
        sound = f.suffix.lower() == ".m4a"
        icon = Gtk.Image(icon_name="audio-input-microphone-symbolic" if sound else "image-x-generic-symbolic", pixel_size=36, width_request=210, height_request=124)
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER)
        badge = label("", "badge", halign=Gtk.Align.END, valign=Gtk.Align.END, margin_end=8, margin_bottom=8, visible=False)
        over = Gtk.Overlay(child=icon)
        over.add_overlay(pic)
        over.add_overlay(badge)
        b = Gtk.Button(child=over, css_classes=["thumb"] + (["sound"] if sound else []), overflow=Gtk.Overflow.HIDDEN, tooltip_text=f"Open {f.name}")
        b.connect("clicked", lambda *_: self.open_path(f))
        st = f.stat()
        name = label(f.stem, "heading", xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE, hexpand=True, max_width_chars=18)
        when = label(f"{datetime.fromtimestamp(st.st_mtime):%d %b, %H:%M}  ·  {human(st.st_size)}", "soft", "caption", xalign=0, ellipsize=Pango.EllipsizeMode.END)
        pop = Gtk.Popover()
        items = column(spacing=2)
        for text, act in (("Rename", self.rename), ("Show in folder", self.reveal), ("Move to trash", self.trash)):
            m = Gtk.Button(label=text, css_classes=["flat"])
            m.connect("clicked", lambda *_, act=act: (pop.popdown(), act(f)))
            items.append(m)
        pop.set_child(items)
        more = Gtk.MenuButton(icon_name="view-more-symbolic", popover=pop, css_classes=["flat", "circular"], valign=Gtk.Align.CENTER, tooltip_text="More")

        def show(job):
            thumb, text = job.result()
            if thumb:
                pic.set_filename(str(thumb))
                icon.set_opacity(0)
            badge.set_label(text)
            badge.set_visible(bool(text))
            return False
        pool.submit(describe, f).add_done_callback(lambda job: job.exception() or GLib.idle_add(show, job))
        return column(b, line(column(name, when, spacing=0), more, spacing=4), spacing=8)

    def reveal(self, f):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(f))).open_containing_folder(self, None, None)

    def rename(self, f):
        entry = Gtk.Entry(text=f.stem, activates_default=True)
        d = Adw.AlertDialog(heading="Rename", extra_child=entry)
        d.add_response("no", "Cancel")
        d.add_response("yes", "Rename")
        d.set_default_response("yes")

        def answer(_d, res):
            name = re.sub(r"[/\x00]", " ", entry.get_text()).strip(" .")
            if res == "yes" and name and name != f.stem:
                f.rename(recorder.free_path(f.with_name(name + f.suffix)))
                self.fill_library()
        d.connect("response", answer)
        d.present(self)

    def trash(self, f):
        try:
            Gio.File.new_for_path(str(f)).trash(None)
            self.toast(f"Moved {f.name} to the trash")
        except GLib.Error as e:
            self.toast(e.message)
        self.fill_library()

    # ---------- keeping the window up to date ----------
    def tick(self):
        if self.counting:
            left = self.counting - time.monotonic()
            self.count.set_label(str(int(left) + 1))
            if left <= 0:
                self.begin()
        self.count.set_visible(bool(self.counting))
        if self.studio.recording:
            for t in (self.time, self.big_time):
                t.set_label(clock(self.studio.recorder.seconds))
        live = self.studio.live and not self.starting
        cut = self.studio.mixer and self.studio.mixer.cut
        if live and cut and cut.sideways:
            cut.sideways = False
            standing = TURNS[self.cfg["turn"]][1] in (90, 270)
            self.toast(f"You seem to be on your side. Set Position to {'Sideways' if standing else 'Upright'} in the settings.")
        v = max(0.0, min(1.0, (self.level + 50) / 50)) if live else 0.0
        self.level = max(-80, self.level - 5)
        if live or self.wave.levels[-1]:
            self.wave.push(v)
            if self.voice and self.studio.recorder.state != recorder.PAUSED:
                self.big_wave.push(v)
        if self.zoomed_at and time.monotonic() - self.zoomed_at > .8:
            self.zoomed_at = 0
            top = self.studio.phone and self.studio.phone.zoom_limit()
            if top:  # this camera cannot zoom further
                self.zoom = top
                self.busy = True
                self.zoom_scale.set_range(1, top)
                self.zoom_scale.set_value(top)
                self.busy = False
        if live:
            # Screen mode already works the computer hard, so there the recording comes first
            k = 0 if self.screen_mode else self.get_surface().get_scale() if self.get_surface() else 1
            self.preview.fit(round(self.picture.get_width() * k), round(self.picture.get_height() * k))
        want = "voice" if self.voice and live else "picture" if live and self.preview.started else "off"
        if self.stage.get_visible_child_name() != want:
            self.stage.set_visible_child_name(want)
        return True

    def update(self):
        live, state, on, voice = self.studio.live and not self.starting, self.studio.recorder.state, self.studio.recording, self.voice
        paused, idle = state == recorder.PAUSED, not on and not self.saving
        photo = self.cfg["mode"] == "photo"
        self.tray.show("paused" if paused else "recording" if on else "ready")
        d = self.device
        ready = bool(d and d.state == "device")

        screen = self.screen_mode
        self.off_icon.set_from_icon_name("audio-input-microphone-symbolic" if voice else "video-display-symbolic" if screen else "camera-video-symbolic")
        self.off_icon.set_css_classes(["hero", "voice"] if voice else ["hero", "screen"] if screen else ["hero"])
        what = "microphone" if voice else "camera"
        self.off_title.set_label("Starting..." if self.starting else "Share your screen with your face on it" if screen else f"Your {what} is off")
        needs = PHONE in (self.camera, self.mic) or self.camera not in (NONE, LAPTOP)
        self.off_text.set_label("One moment" if self.starting else "Plug in your phone, or pick the laptop below" if needs and not ready else f"Ready with {d.label.split(': ')[-1]}" if needs else "Ready with this laptop")
        self.on_btn.set_label("Choose Screen or Window" if screen else f"Turn On {what.title()}")
        self.on_btn.set_opacity(0 if self.starting else 1)
        self.on_btn.set_sensitive(not self.starting)

        self.shutter.set_css_classes(["shutter"] + (["photo"] if photo else []) + (["busy"] if on or self.counting else []))
        self.shutter.set_tooltip_text("Take a photo (Space)" if photo else "Stop and save (Space)" if on else "Record (Space)")
        self.shutter.set_sensitive(not self.starting and not self.saving)
        self.hold.set_opacity(1 if on else 0)
        self.hold.set_sensitive(on)
        self.hold.set_icon_name("media-playback-start-symbolic" if paused else "media-playback-pause-symbolic")
        self.hold.set_tooltip_text(self.tip("Resume" if paused else "Pause", "pause"))
        self.handle.set_visible(screen and self.look.face)
        self.live_view.set_margin_top(50 if screen else 0)      # keep the whole picture clear of the
        self.live_view.set_margin_bottom(160 if screen else 0)  # controls, so the face can be dragged
        self.tune.set_visible(not voice)
        self.back_btn.set_visible(not voice)
        self.backs.refresh()
        phone_cam_on = self.camera not in (LAPTOP, NONE)
        self.zoom_row.set_sensitive(live)
        self.zoom_row.set_visible(phone_cam_on or screen or self.cfg["adjust"] or self.look.back != backdrop.NONE)
        self.torch_row.set_visible(phone_cam_on)
        self.torch_row.set_sensitive(live)
        self.adjust_row.set_visible(not screen)
        self.adjust_row.set_sensitive(not on and not self.starting)
        self.colour_box.set_visible(screen or self.cfg["adjust"])
        self.face_box.set_visible(screen)
        self.again.set_sensitive(self.share.active and not on)
        self.shot.set_opacity(0 if voice or photo else 1)
        self.shot.set_sensitive(live and not voice and not photo)
        self.power.set_sensitive(live and idle)
        self.time.set_visible(on and not voice)
        self.time.set_css_classes(["timer", "paused"] if paused else ["timer"])
        if idle:
            self.time.set_label(clock(0))
            self.big_time.set_label(clock(0))
        free = idle and not self.starting
        for w in (self.modes, self.cam_drop, self.mic_drop, self.setup, self.dev_row, self.folder_row):
            w.set_sensitive(free)
        self.cam_drop.set_visible(not voice)
        phone_cam = self.camera not in (LAPTOP, NONE)
        self.setup.set_visible(phone_cam)
        self.shift_row.set_visible(phone_cam and self.mic == LAPTOP)
        self.gear.set_visible(self.stack.get_visible_child_name() == "record")

        wifi = bool(d and d.wifi)
        self.dot.set_css_classes(["dot", "on"] if ready else ["dot", "wait"] if d else ["dot"])
        self.chip_text.set_label(f"{d.label.split(': ')[-1]}  ·  {'Wi-Fi' if wifi else 'USB'}" if ready else "Tap Allow on the phone" if d else "No phone")
        self.wifi_btn.set_label("Turn off" if wifi else "Connect" if self.cfg["wifi"] and not d else "Set up")
        self.wifi_row.set_subtitle("Connected without a cable" if wifi else "Use the phone without a cable")

    def closing(self, *_):
        if self.studio.recording or self.saving:
            self.toast("Saving your recording...")
            if self.saving:
                GLib.timeout_add(300, lambda: self.saving or (self.close(), False)[1])
            else:
                self.stop_recording(then=self.close)
            return True
        self.studio.turn_off()
        self.share.close()
        return False


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        win = self.get_active_window()
        if not win:
            Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
            css = Gtk.CssProvider()
            css.load_from_path(str(Path(__file__).with_name("style.css")))
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER)
            win = Window(self)
        win.present()


def main():
    return App().run(None)
