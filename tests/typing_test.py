"""Run by typing_test.sh, inside sway."""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from lumen import input as pad, osk  # noqa: E402

TEXT = "-مرحبا بالعالم é ok؟"


def activate(app):
    window = Gtk.ApplicationWindow(application=app)
    entry = Gtk.Entry()
    window.set_child(entry)
    window.present()
    entry.grab_focus()
    out = pad.Out.__new__(pad.Out)      # without the virtual keyboard: no uinput here
    out.charmap, out.tap = osk.CHARMAP, lambda *_: None

    def type_it():
        threading.Thread(target=out.type_text, args=(TEXT,), daemon=True).start()
        GLib.timeout_add_seconds(3, check)
        return False

    def check():
        got = entry.get_text()
        print("PASS" if got == TEXT else f"FAIL: {got!r}")
        app.quit()
        return False

    GLib.timeout_add_seconds(2, type_it)


app = Gtk.Application()
app.connect("activate", activate)
app.run([])
