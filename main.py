"""EchoLink entry point.

Run the application with::

    python main.py

EchoLink works fully offline: it only uses the speaker, microphone, screen
and camera of this device.
"""

from __future__ import annotations

import logging
import os
import sys


def _configure_logging() -> None:
    """Write log messages to the console and to the user's EchoLink log folder."""
    handlers = []
    if sys.stdout is not None:
        try:
            handlers.append(logging.StreamHandler(sys.stdout))
        except Exception:
            pass
    try:
        from core.paths import log_dir

        handlers.append(logging.FileHandler(str(log_dir() / "echolink.log"), encoding="utf-8"))
    except Exception:
        pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
        force=True,
    )


def main() -> None:
    _configure_logging()

    # Kivy reads its configuration before the window is created.
    os.environ.setdefault("KIVY_NO_ARGS", "1")

    from kivy.core.window import Window
    from kivy.utils import get_color_from_hex

    from core.paths import is_android
    from ui.app import EchoLinkApp
    from ui.theme import PALETTE, ensure_fonts

    ensure_fonts()
    Window.clearcolor = get_color_from_hex(PALETTE["bg_deep"])
    if not is_android():
        Window.title = "EchoLink"
        try:
            Window.size = (1180, 780)
        except Exception:
            pass
    else:
        Window.title = "EchoLink"

    EchoLinkApp().run()


if __name__ == "__main__":
    main()
