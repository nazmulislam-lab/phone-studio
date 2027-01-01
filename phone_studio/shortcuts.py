"""Keys that work while another app is in front, through the desktop's own global shortcuts."""
import random

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BUS, PATH, IFACE = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.GlobalShortcuts"
KEYS = {"record": ("Start recording, or stop and save", "CTRL+ALT+r"), "pause": ("Pause or resume the recording", "CTRL+ALT+p")}


class Shortcuts:
    """The desktop asks the user once, and remembers the answer. The keys are only taken while the app is open.

    pressed(name) runs on each press. changed() runs when self.keys, {name: "the key as the desktop writes it"}, changes.
    Without desktop support self.keys stays empty and everything else in the app still works."""

    def __init__(self, app_id, pressed, changed):
        self.pressed, self.changed = pressed, changed
        self.keys, self.session, self.problem = {}, None, None
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        # Started from a terminal, the desktop cannot tell which app this is unless told.
        # It refuses when it already knows, which is fine.
        self.bus.call(BUS, PATH, "org.freedesktop.host.portal.Registry", "Register", GLib.Variant("(sa{sv})", (app_id, {})), None, 0, -1, None, self._registered)

    def _registered(self, bus, res):
        try:
            bus.call_finish(res)
        except GLib.Error:
            pass
        self._call("CreateSession", "(a{sv})", ({"session_handle_token": GLib.Variant("s", f"ps{random.getrandbits(40)}")},), self._created)

    def _created(self, r):
        self.session = r["session_handle"]
        self.bus.signal_subscribe(BUS, IFACE, "Activated", PATH, None, 0, self._activated)
        self.bus.signal_subscribe(BUS, IFACE, "ShortcutsChanged", PATH, None, 0, self._edited)
        wanted = [(name, {"description": GLib.Variant("s", text), "preferred_trigger": GLib.Variant("s", key)}) for name, (text, key) in KEYS.items()]
        self._call("BindShortcuts", "(oa(sa{sv})sa{sv})", (self.session, wanted, "", {}), lambda r: self._bound(r.get("shortcuts", [])))

    def _bound(self, shortcuts):
        self.keys = {name: about.get("trigger_description", "") for name, about in shortcuts}
        self.changed()

    def _activated(self, _b, _s, _p, _i, _n, params):
        session, name, *_ = params.unpack()
        if session == self.session and name in KEYS:
            self.pressed(name)

    def _edited(self, _b, _s, _p, _i, _n, params):
        session, shortcuts = params.unpack()
        if session == self.session:
            self._bound(shortcuts)

    def _call(self, method, sig, args, done):
        token = f"ps{random.getrandbits(40)}"
        args[-1]["handle_token"] = GLib.Variant("s", token)
        handle = f"{PATH}/request/{self.bus.get_unique_name()[1:].replace('.', '_')}/{token}"

        def response(_b, _s, _p, _i, _n, params):
            self.bus.signal_unsubscribe(sub)
            code, results = params.unpack()
            if code:
                self.problem = f"{method} was refused ({code})"
            else:
                done(results)
        sub = self.bus.signal_subscribe(BUS, "org.freedesktop.portal.Request", "Response", handle, None, 0, response)

        def replied(bus, res):
            try:
                bus.call_finish(res)
            except GLib.Error as e:
                self.bus.signal_unsubscribe(sub)
                self.problem = e.message
        self.bus.call(BUS, PATH, IFACE, method, GLib.Variant(sig, args), None, 0, -1, None, replied)
