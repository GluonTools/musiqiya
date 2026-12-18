"""Musiqiya: search YouTube for music, download it, see what you listen to most."""
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402  (after require_version)

from .library import Library  # noqa: E402
from .settings import Settings  # noqa: E402
from .ui.common import CSS  # noqa: E402
from .ui.window import MainWindow  # noqa: E402
from .youtube import YouTube  # noqa: E402

APP_ID = "io.github.agussomacal.Musiqiya"


class MusiqiyaApp(Adw.Application):
    def __init__(self, application_id: str = APP_ID, **window_args):
        super().__init__(application_id=application_id, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window_args = window_args   # tests pass a fake backend, opener, library…
        self.window: MainWindow | None = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_string(CSS.decode())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        if self.window is None:
            args = dict(self.window_args)
            args.setdefault("library", Library())
            args.setdefault("settings", Settings.load())
            Path(args["settings"].music_folder).expanduser().mkdir(parents=True, exist_ok=True)
            args.setdefault("backend", YouTube())
            self.window = MainWindow(self, **args)
        self.window.present()


def main(argv=None) -> int:
    return MusiqiyaApp().run(sys.argv if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
