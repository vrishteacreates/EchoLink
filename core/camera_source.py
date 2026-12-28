"""Camera sources for light reception.

* Desktop (Windows / Linux / macOS): OpenCV ``VideoCapture``.  Each call to
  :meth:`read` returns a new RGB frame as a NumPy array.
* Android: Kivy's built-in camera provider (``kivy.core.camera.Camera``),
  which wraps the Android camera through PyJNIus inside python-for-android.
  Frames are read back from the camera texture.  This code path is included
  for completeness but has NOT been validated on physical Android hardware;
  see the Android section of the README.

Both classes return RGB ``uint8`` arrays so the rest of the application does
not need to know where the frames came from.
"""

from __future__ import annotations

import os
import time
from typing import Optional

import numpy as np


class CameraError(RuntimeError):
    """Raised when a camera cannot be opened or does not deliver frames."""


class OpenCVCamera:
    """Desktop camera backed by OpenCV (DirectShow on Windows)."""

    def __init__(self, index: int = 0, width: int = 640, height: int = 480) -> None:
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        self._cap = None

    def open(self) -> None:
        try:
            import cv2
        except Exception as exc:  # pragma: no cover - OpenCV missing
            raise CameraError("OpenCV is not installed. Run: pip install opencv-python") from exc

        backends = []
        if os.name == "nt":
            backends.append(("DirectShow", cv2.CAP_DSHOW))
        backends.append(("default", cv2.CAP_ANY))

        last_error: Optional[Exception] = None
        for name, backend in backends:
            cap = cv2.VideoCapture(self.index, backend)
            if not cap.isOpened():
                cap.release()
                continue
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            # Read a few frames so auto-exposure has time to settle.
            frame = None
            for _ in range(8):
                ok, frame = cap.read()
                if ok and frame is not None:
                    break
                time.sleep(0.03)
            if frame is None:
                cap.release()
                continue
            self._cap = cap
            return

        raise CameraError(
            f"Could not open camera {self.index}. Make sure a webcam is connected, not used by another app, "
            "and that camera access is enabled (Windows Settings > Privacy & security > Camera). "
            "If this is the only camera, try camera index 0 in Settings."
        )

    def read(self) -> Optional[np.ndarray]:
        """Return the next frame as an RGB uint8 array, or None on failure."""
        if self._cap is None:
            return None
        ok, frame = self._cap.read()
        if not ok or frame is None:
            return None
        import cv2

        return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    def close(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None


class AndroidKivyCamera:
    """Android camera backed by Kivy's built-in camera provider.

    Kivy's Android camera uses the platform camera API through PyJNIus and is
    part of python-for-android, so no extra recipe is required.  Reading raw
    pixels from its texture depends on the device/provider and must be
    validated on real hardware.
    """

    def __init__(self, index: int = 0, width: int = 640, height: int = 480) -> None:
        self.index = int(index)
        self.width = int(width)
        self.height = int(height)
        self._camera = None

    def open(self) -> None:
        try:
            from kivy.core.camera import Camera
        except Exception as exc:
            raise CameraError("Kivy camera provider is not available on this device.") from exc
        try:
            camera = Camera(index=self.index, resolution=(self.width, self.height), play=True)
        except Exception as exc:
            raise CameraError(f"Could not open Android camera {self.index}: {exc}") from exc
        if camera is None:
            raise CameraError("No Android camera is available or camera permission was not granted.")
        self._camera = camera
        # Give the camera a moment to deliver its first preview frame.
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            if getattr(camera, "texture", None) is not None:
                break
            time.sleep(0.05)

    def read(self) -> Optional[np.ndarray]:
        camera = self._camera
        if camera is None:
            return None
        texture = getattr(camera, "texture", None)
        if texture is None:
            return None
        try:
            width, height = int(texture.size[0]), int(texture.size[1])
            buf = texture.pixels
            arr = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 4)
            return arr[::-1, :, :3].copy()   # RGBA (bottom-up) -> RGB (top-down)
        except Exception:
            return None

    def close(self) -> None:
        camera = self._camera
        self._camera = None
        if camera is not None:
            try:
                camera.stop()
            except Exception:
                pass


def create_camera(index: int = 0, width: int = 640, height: int = 480):
    """Return the appropriate camera source for the current platform."""
    from .paths import is_android

    if is_android():
        return AndroidKivyCamera(index=index, width=width, height=height)
    return OpenCVCamera(index=index, width=width, height=height)
