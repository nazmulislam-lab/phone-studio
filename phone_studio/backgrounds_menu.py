"""The menu of backgrounds: blur, none, colours, built-in pictures and your own."""
import shutil
from pathlib import Path

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from . import backdrop
from .recorder import free_path

OWN = Path(GLib.get_user_data_dir()) / "phone-studio" / "backgrounds"
SIZE = (176, 112)  # twice the size on screen, so it stays sharp


class BackgroundsMenu(Gtk.Popover):
    def __init__(self, win):
        super().__init__()
        self.win, self.tiles = win, {}
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=10, row_spacing=10, min_children_per_line=4, max_children_per_line=4)
        self.note = Gtk.Label(label="An untouched copy of your camera is saved too.", css_classes=["soft", "caption"], wrap=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, css_classes=["backs"])
        box.append(Gtk.Label(label="Background", css_classes=["heading"], xalign=0))
        box.append(self.grid)
        box.append(self.note)
        self.set_child(box)
        self.fill()

    def fill(self):
        self.grid.remove_all()
        self.tiles = {}
        self.tile(backdrop.NONE, "Original", icon="camera-video-symbolic")
        self.tile(backdrop.BLUR, "Blur", icon="weather-fog-symbolic")
        self.tile(backdrop.CLEAR, "Just me", icon="avatar-default-symbolic", tip="No background: only you, on top of your screen")
        for name, file in backdrop.PICTURES:
            self.tile(str(file), name, file=file)
        for name, colour in backdrop.COLOURS:
            self.tile(colour, name, colour=colour)
        for file in [f for f in self.win.cfg["pictures"] if Path(f).exists()]:
            self.tile(file, Path(file).stem, file=file, own=True)
        self.tile(None, "Add picture", icon="list-add-symbolic")
        self.refresh()

    def tile(self, back, name, icon=None, colour=None, file=None, own=False, tip=None):
        if file or colour:
            art = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
            try:
                a = backdrop.picture(str(file or colour), *SIZE)
                art.set_paintable(Gdk.MemoryTexture.new(*SIZE, Gdk.MemoryFormat.R8G8B8, GLib.Bytes.new(a.tobytes()), SIZE[0] * 3))
            except GLib.Error:
                return
        else:
            art = Gtk.Image(icon_name=icon, pixel_size=22)
        frame = Gtk.Overlay(child=Gtk.Box(width_request=88, height_request=56))  # the picture must not decide the size
        frame.add_overlay(art)
        b = Gtk.Button(child=frame, css_classes=["back"], overflow=Gtk.Overflow.HIDDEN, tooltip_text=tip or name)
        b.connect("clicked", lambda *_: self.add() if back is None else self.win.set_back(back))
        top = Gtk.Overlay(child=b)
        if own:
            x = Gtk.Button(icon_name="window-close-symbolic", css_classes=["back-remove"], halign=Gtk.Align.END, valign=Gtk.Align.START, tooltip_text="Remove from this list")
            x.connect("clicked", lambda *_: self.remove_own(back))
            top.add_overlay(x)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.append(top)
        box.append(Gtk.Label(label=name, css_classes=["back-name"], ellipsize=Pango.EllipsizeMode.END, max_width_chars=10))
        self.grid.append(box)
        self.tiles[back] = (b, box.get_parent())

    def refresh(self):
        """Show what is chosen, and only what makes sense in this mode."""
        now = self.win.look.back
        for back, (b, child) in self.tiles.items():
            b.set_css_classes(["back", "on"] if back == now else ["back"])
            if back == backdrop.CLEAR:
                child.set_visible(self.win.screen_mode)
        self.note.set_visible(now != backdrop.NONE)

    def add(self):
        self.popdown()
        kinds = Gtk.FileFilter(name="Pictures")
        kinds.add_pixbuf_formats()
        files = Gio.ListStore.new(Gtk.FileFilter)
        files.append(kinds)

        def done(d, res):
            try:
                self.add_file(d.open_finish(res).get_path())
            except GLib.Error as e:
                if not e.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.win.toast("That picture could not be opened")
        Gtk.FileDialog(title="Choose a background picture", filters=files).open(self.win, None, done)

    def add_file(self, path):
        """Keep our own copy, so it still works if the picture is moved."""
        GdkPixbuf.Pixbuf.new_from_file_at_size(path, 64, 64)  # raises an error if it is not a picture
        OWN.mkdir(parents=True, exist_ok=True)
        copy = free_path(OWN / Path(path).name)
        shutil.copyfile(path, copy)
        self.win.save(pictures=[*self.win.cfg["pictures"], str(copy)])
        self.fill()
        self.win.set_back(str(copy))

    def remove_own(self, file):
        if self.win.look.back == file and not self.win.set_back(backdrop.NONE):
            return
        self.win.save(pictures=[f for f in self.win.cfg["pictures"] if f != file])
        if Path(file).parent == OWN:
            Path(file).unlink(missing_ok=True)  # only our copy; the person's own picture stays
        self.fill()
