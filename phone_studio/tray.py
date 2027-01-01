"""The icon in the top bar: ready, recording or paused. Desktops without room for one just don't show it."""
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

WATCHER, IFACE, PATH = "org.kde.StatusNotifierWatcher", "org.kde.StatusNotifierItem", "/StatusNotifierItem"
ICONS = Path(__file__).resolve().with_name("icons")
TEXT = {"ready": "Ready", "recording": "Recording", "paused": "Paused"}
PROPS = {"Category": "s", "Id": "s", "Title": "s", "Status": "s", "IconName": "s", "IconThemePath": "s", "IconAccessibleDesc": "s", "ToolTip": "(sa(iiay)ss)", "ItemIsMenu": "b", "Menu": "o"}
XML = f"""<node><interface name="{IFACE}">
{"".join(f'<property name="{k}" type="{t}" access="read"/>' for k, t in PROPS.items())}
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
<signal name="NewIcon"/><signal name="NewTitle"/><signal name="NewToolTip"/>
</interface></node>"""

# Ubuntu removes an icon that has no menu
MENU, MENU_IFACE = "/StatusNotifierItem/Menu", "com.canonical.dbusmenu"
MENU_XML = f"""<node><interface name="{MENU_IFACE}">
<property name="Version" type="u" access="read"/><property name="Status" type="s" access="read"/>
<property name="TextDirection" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/><arg type="u" direction="out"/><arg type="(ia{{sv}}av)" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" direction="in"/><arg type="as" direction="in"/><arg type="a(ia{{sv}})" direction="out"/></method>
<method name="GetProperty"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
<method name="Event"><arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="in"/><arg type="u" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/></method>
<method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/></method>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{{sv}})"/><arg type="a(ias)"/></signal>
<signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface></node>"""
ACTIONS = {1: "record", 2: "pause", 3: "open"}


class Tray:
    def __init__(self, chosen):
        """chosen(name) runs when the user picks "record", "pause" or "open"."""
        self.chosen, self.state, self.version = chosen, "ready", 1
        self.token = None  # the desktop's permission to bring the window to the front
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.register_object(PATH, Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], self._called, self._read, None)
        self.bus.register_object(MENU, Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0], self._menu_called, self._menu_read, None)
        # Runs now, and again whenever the top bar restarts
        Gio.bus_watch_name_on_connection(self.bus, WATCHER, Gio.BusNameWatcherFlags.NONE, lambda *_: self._join(), None)

    def show(self, state):
        if state != self.state:
            self.state = state
            for s in ("NewIcon", "NewTitle", "NewToolTip"):
                self.bus.emit_signal(None, PATH, IFACE, s, None)
            new = [(i, about) for i, about in self._items().items() if i]
            self.bus.emit_signal(None, MENU, MENU_IFACE, "ItemsPropertiesUpdated", GLib.Variant("(a(ia{sv})a(ias))", (new, [])))
            self.version += 1
            self.bus.emit_signal(None, MENU, MENU_IFACE, "LayoutUpdated", GLib.Variant("(ui)", (self.version, 0)))

    def _join(self):
        self.bus.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem", GLib.Variant("(s)", (PATH,)), None, 0, -1, None, None)

    def _called(self, _b, _s, _p, _i, method, args, call):
        call.return_value(None)
        if method == "ProvideXdgActivationToken":
            self.token = args.unpack()[0]
        else:
            self.chosen("open")

    def _read(self, _b, _s, _p, _i, name):
        title = f"Phone Studio: {TEXT[self.state]}"
        value = {"Category": "ApplicationStatus", "Id": "phone-studio", "Title": title, "Status": "Active", "IconName": str(ICONS / f"phonestudio-{self.state}.svg"),
                 "IconThemePath": "", "IconAccessibleDesc": title, "ToolTip": ("", [], title, ""), "ItemIsMenu": True, "Menu": MENU}[name]
        return GLib.Variant(PROPS[name], value)

    # ---------- the menu ----------
    def _items(self):
        on = self.state != "ready"
        texts = {1: "Stop and save" if on else "Start recording", 2: "Resume" if self.state == "paused" else "Pause", 3: "Open Phone Studio"}
        items = {i: {"label": GLib.Variant("s", t), "enabled": GLib.Variant("b", on or i != 2), "visible": GLib.Variant("b", True)} for i, t in texts.items()}
        return {0: {"children-display": GLib.Variant("s", "submenu")}, **items}

    def _menu_read(self, _b, _s, _p, _i, name):
        return {"Version": GLib.Variant("u", 3), "Status": GLib.Variant("s", "normal"), "TextDirection": GLib.Variant("s", "ltr"), "IconThemePath": GLib.Variant("as", [])}[name]

    def _menu_called(self, _b, _s, _p, _i, method, args, call):
        a, items, answer, picked = args.unpack(), self._items(), None, []
        if method == "GetLayout":
            children = [GLib.Variant("(ia{sv}av)", (i, items[i], [])) for i in ACTIONS] if a[0] == 0 else []
            answer = GLib.Variant("(u(ia{sv}av))", (self.version, (a[0], items.get(a[0], {}), children)))
        elif method == "GetGroupProperties":
            answer = GLib.Variant("(a(ia{sv}))", ([(i, items[i]) for i in a[0] or items if i in items],))
        elif method == "GetProperty":
            answer = GLib.Variant("(v)", (items.get(a[0], {}).get(a[1], GLib.Variant("s", "")),))
        elif method == "AboutToShow":
            answer = GLib.Variant("(b)", (False,))
        elif method == "AboutToShowGroup":
            answer = GLib.Variant("(aiai)", ([], []))
        elif method == "Event":
            picked = [a[:2]]
        elif method == "EventGroup":
            picked, answer = [e[:2] for e in a[0]], GLib.Variant("(ai)", ([],))
        call.return_value(answer)
        for i, kind in picked:
            if kind == "clicked" and i in ACTIONS:
                self.chosen(ACTIONS[i])
