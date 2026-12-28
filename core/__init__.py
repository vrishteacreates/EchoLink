"""EchoLink core: protocol, audio and light modems, storage and platform bridges.

Nothing in this package imports Kivy, so every module can be reused from
scripts, tests and the GUI alike.  No module in this package opens a network
socket or performs any network I/O: EchoLink communicates only through the
speaker, microphone, screen and camera.
"""

__version__ = "1.0.0"
__app_name__ = "EchoLink"
