"""Screen sharing through the desktop's own "choose what to share" window."""
import os
import random

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BUS, PATH, IFACE = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.ScreenCast"
SCREEN, WINDOW, CURSOR_IN_PICTURE = 1, 2, 2


class ScreenShare:
    """Nothing is captured until the user picks a screen or window. Call from the main thread."""

    def __init__(self, on_closed):
        self.on_closed = on_closed
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.session = self.node = None
        self.subs = []

    @property
    def active(self):
        return self.node is not None

    def request(self, done, failed):
        self.close()
        token = lambda: f"phonestudio{random.getrandbits(40)}"  # noqa: E731

        def created(r):
            self.session = r["session_handle"]
            self.subs.append(self.bus.signal_subscribe(BUS, "org.freedesktop.portal.Session", "Closed", self.session, None, 0, lambda *_: self._closed()))
            self._call("SelectSources", "(oa{sv})", (self.session, {"types": GLib.Variant("u", SCREEN | WINDOW), "multiple": GLib.Variant("b", False),
                       "cursor_mode": GLib.Variant("u", CURSOR_IN_PICTURE)}), selected, failed)

        def selected(_):
            self._call("Start", "(osa{sv})", (self.session, "", {}), started, failed)

        def started(r):
            self.node = r["streams"][0][0]
            done()
        self._call("CreateSession", "(a{sv})", ({"session_handle_token": GLib.Variant("s", token())},), created, failed)

    def _call(self, method, sig, args, done, failed):
        token = f"ps{random.getrandbits(40)}"
        args[-1]["handle_token"] = GLib.Variant("s", token)
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        handle = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        sub = None

        def response(_b, _s, _p, _i, _n, params):
            self.bus.signal_unsubscribe(sub)
            code, results = params.unpack()
            if code:
                self.close()
                failed("Screen sharing was cancelled.")
            else:
                done(results)
        sub = self.bus.signal_subscribe(BUS, "org.freedesktop.portal.Request", "Response", handle, None, 0, response)

        def replied(bus, res):
            try:
                bus.call_finish(res)
            except GLib.Error as e:
                self.bus.signal_unsubscribe(sub)
                failed(f"This desktop could not share the screen: {e.message}")
        self.bus.call(BUS, PATH, IFACE, method, GLib.Variant(sig, args), None, 0, -1, None, replied)

    def source(self):
        """A GStreamer source for what the user picked."""
        out, fds = self.bus.call_with_unix_fd_list_sync(BUS, PATH, IFACE, "OpenPipeWireRemote", GLib.Variant("(oa{sv})", (self.session, {})), None, 0, -1, None, None)
        self.fd = fds.get(out.unpack()[0])
        return f"pipewiresrc name=pipewire fd={self.fd} path={self.node} do-timestamp=true keepalive-time=200 always-copy=true ! video/x-raw"

    def _closed(self):
        was, self.session = self.active, None
        self.close()
        if was:
            self.on_closed()

    def close(self):
        for s in self.subs:
            self.bus.signal_unsubscribe(s)
        self.subs = []
        if self.session:
            self.bus.call(BUS, self.session, "org.freedesktop.portal.Session", "Close", None, None, 0, -1, None, None)
        self.session = self.node = None
        fd, self.fd = self.fd, None
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    fd = None
