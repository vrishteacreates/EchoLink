"""Camera receiver for light transmissions.

Worker loop (one background thread):

1.  Open the camera (OpenCV on desktop, Kivy camera on Android).
2.  For every frame, record ``(timestamp, mean_brightness_of_centre_ROI)``.
    The centre 50 % x 50 % region is where the user aims the sender's screen
    or flashlight; using the centre avoids bright windows at the edges.
3.  Send a throttled preview frame and brightness reading to the UI.
4.  Whenever the brightness in the last 0.6 s swings by at least
    ``min_contrast`` gray levels, the decoder is run on the buffered series
    every 0.3 s.  Real transmission frames are found within a fraction of a
    second after their last cell has been captured.
5.  If brightness stays flat for 2.6 s after a substantial flash pattern and
    no valid frame was found, a clear error is reported (corrupted/partial).
6.  After a message or an error the buffer is reset (keeping a short
    pre-roll) and the receiver keeps looking for the next transmission.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Callable, List, Optional

import numpy as np

from .camera_source import CameraError, create_camera
from .errors import ReceiverError
from .light_decoder import (
    ERR_CRC,
    ERR_FRAMING,
    ERR_NO_FRAME,
    ERR_WEAK_SIGNAL,
    LightDecodeResult,
    LightDecoder,
)
from .light_encoder import LightConfig

log = logging.getLogger("echolink.light")

LIGHT_HINTS = {
    ERR_CRC: "Reduce glare, steady the camera, or raise the screen brightness.",
    ERR_FRAMING: "Keep the camera pointed at the sender until the transmission finishes.",
    ERR_NO_FRAME: "Hold both devices steady and keep the whole bright area inside the camera view.",
    ERR_WEAK_SIGNAL: "Get closer and avoid bright ambient light.",
}

DECODE_INTERVAL_S = 0.30
SILENCE_TIMEOUT_S = 2.6
HISTORY_S = 200.0
PREVIEW_INTERVAL_S = 0.05
MIN_MODULATED_FOR_ERROR_S = 0.8


class LightReceiver:
    """Background camera receiver for EchoLink light messages."""

    def __init__(
        self,
        on_state: Optional[Callable[[str], None]] = None,
        on_level: Optional[Callable[[float, float], None]] = None,
        on_preview: Optional[Callable[[np.ndarray], None]] = None,
        on_message: Optional[Callable[[LightDecodeResult], None]] = None,
        on_error: Optional[Callable[[ReceiverError], None]] = None,
    ) -> None:
        self.on_state = on_state
        self.on_level = on_level
        self.on_preview = on_preview
        self.on_message = on_message
        self.on_error = on_error

        self._lock = threading.Lock()
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._decoder: Optional[LightDecoder] = None
        self._config = LightConfig()
        self._min_contrast = 12.0
        self._camera_index = 0
        self._camera_factory = None

    # ------------------------------------------------------------------ API
    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(
        self,
        *,
        camera_index: int = 0,
        config: Optional[LightConfig] = None,
        min_contrast: float = 12.0,
        camera_factory=None,
        on_state=None,
        on_level=None,
        on_preview=None,
        on_message=None,
        on_error=None,
    ) -> bool:
        """Start watching the camera.  Returns False if already running."""
        for name, value in (("on_state", on_state), ("on_level", on_level), ("on_preview", on_preview),
                            ("on_message", on_message), ("on_error", on_error)):
            if value is not None:
                setattr(self, name, value)

        with self._lock:
            if self._running:
                return False
            old = self._thread
        if old is not None and old.is_alive():
            old.join(timeout=0.8)

        self._config = config or LightConfig()
        self._min_contrast = float(min_contrast)
        self._decoder = LightDecoder(self._config, min_contrast=self._min_contrast)
        self._camera_index = int(camera_index)
        self._camera_factory = camera_factory or create_camera
        self._stop_event = threading.Event()
        with self._lock:
            self._running = True
            self._thread = threading.Thread(target=self._run, name="EchoLink-LightRX", daemon=True)
            self._thread.start()
        return True

    def stop(self) -> None:
        """Ask the camera loop to stop.  'idle' is emitted when it has finished."""
        self._stop_event.set()

    # ----------------------------------------------------------- worker thread
    def _run(self) -> None:
        camera = None
        stop_event = self._stop_event
        try:
            try:
                camera = self._camera_factory(self._camera_index)
                camera.open()
            except CameraError as exc:
                self._finish_error(str(exc), "camera")
                return
            except Exception as exc:  # noqa: BLE001
                self._finish_error(f"Could not start the camera: {exc}", "camera")
                return

            self._emit(self.on_state, "searching")
            self._loop(camera, stop_event)
        finally:
            if camera is not None:
                try:
                    camera.close()
                except Exception:
                    pass
            with self._lock:
                self._running = False
                self._thread = None
            self._emit(self.on_state, "idle")

    def _finish_error(self, message: str, code: str) -> None:
        # The ``finally`` block of ``_run`` closes the camera and emits "idle".
        self._emit(self.on_error, ReceiverError(message, code))

    def _loop(self, camera, stop_event: threading.Event) -> None:
        decoder = self._decoder
        min_contrast = self._min_contrast
        times: List[float] = []
        values: List[float] = []
        recent: "deque[tuple[float, float]]" = deque(maxlen=64)

        state = "searching"
        last_active = 0.0            # time of the last frame with modulation
        prev_frame_t = 0.0
        modulated_accum = 0.0        # seconds of modulation seen in this capture
        last_attempt = 0.0
        last_preview = 0.0
        misses = 0

        def reset_buffer(now: float) -> None:
            nonlocal times, values, recent, state, last_active, modulated_accum, prev_frame_t, last_attempt
            keep_from = now - 0.35
            idx = len(times)
            for i in range(len(times) - 1, -1, -1):
                if times[i] < keep_from:
                    break
                idx = i
            times = times[idx:]
            values = values[idx:]
            recent.clear()
            for tt, vv in zip(times, values):
                recent.append((tt, vv))
            last_active = 0.0
            modulated_accum = 0.0
            prev_frame_t = now
            last_attempt = 0.0
            if state != "searching":
                state = "searching"
                self._emit(self.on_state, state)

        while not stop_event.is_set():
            try:
                frame = camera.read()
            except Exception as exc:  # noqa: BLE001
                log.exception("Camera read failed")
                self._emit(self.on_error, ReceiverError(f"Camera read failed: {exc}", "camera"))
                break
            if frame is None:
                misses += 1
                if misses > 50:
                    self._emit(self.on_error, ReceiverError(
                        "The camera stopped delivering frames. Close other camera apps and restart the camera.",
                        "camera",
                    ))
                    break
                stop_event.wait(0.03)
                continue
            misses = 0
            now = time.monotonic()

            # ---- centre region brightness (0..255) --------------------------
            h, w = frame.shape[:2]
            roi = frame[h // 4: h - h // 4, w // 4: w - w // 4]
            luma = float(roi[..., 0].mean() * 0.299 + roi[..., 1].mean() * 0.587 + roi[..., 2].mean() * 0.114)

            times.append(now)
            values.append(luma)
            recent.append((now, luma))
            cutoff = now - 0.6
            while recent and recent[0][0] < cutoff:
                recent.popleft()
            if len(recent) > 1:
                rv = [v for _, v in recent]
                contrast = max(rv) - min(rv)
            else:
                contrast = 0.0
            modulation = contrast >= min_contrast

            # ---- throttled UI updates ---------------------------------------
            if now - last_preview >= PREVIEW_INTERVAL_S:
                last_preview = now
                preview = frame[::2, ::2] if frame.shape[1] > 420 else frame
                self._emit(self.on_preview, preview)
                self._emit(self.on_level, luma, contrast)

            if modulation:
                dt_frame = min(max(now - prev_frame_t, 0.0), 0.2)
                modulated_accum += dt_frame
                last_active = now
                if state != "receiving":
                    state = "receiving"
                    self._emit(self.on_state, state)
            prev_frame_t = now

            # ---- try to decode while flashes are arriving -------------------
            active_recently = last_active > 0.0 and (now - last_active) < SILENCE_TIMEOUT_S
            if active_recently and (now - last_attempt) >= DECODE_INTERVAL_S and len(times) > 24:
                last_attempt = now
                times, values = self._trim(times, values, now)
                result = decoder.decode(times, values, min_contrast=min_contrast)
                if result.ok:
                    self._emit(self.on_message, result)
                    reset_buffer(now)
                    continue

            # ---- transmission ended without a valid frame? ------------------
            if last_active > 0.0 and not modulation and (now - last_active) >= SILENCE_TIMEOUT_S:
                times, values = self._trim(times, values, now)
                result = decoder.decode(times, values, min_contrast=min_contrast)
                if result.ok:
                    self._emit(self.on_message, result)
                elif modulated_accum >= MIN_MODULATED_FOR_ERROR_S:
                    hint = LIGHT_HINTS.get(result.error_code, "")
                    message = result.error_message + (f" {hint}" if hint else "")
                    self._emit(self.on_error, ReceiverError(message, result.error_code))
                reset_buffer(now)

    @staticmethod
    def _trim(times: List[float], values: List[float], now: float):
        """Drop samples older than ``HISTORY_S`` to bound memory and decode time."""
        cutoff = now - HISTORY_S
        if times and times[0] < cutoff:
            idx = 0
            n = len(times)
            while idx < n and times[idx] < cutoff:
                idx += 1
            return times[idx:], values[idx:]
        return times, values

    @staticmethod
    def _emit(callback, *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            log.exception("LightReceiver callback failed")
