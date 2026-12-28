"""Timing engine for light transmissions (screen flash or Android torch).

The transmitter does not draw anything itself.  It turns an ``EncodedLight``
cell sequence into precisely timed bright/dark states that the UI (or the
Android torch bridge) applies:

* After ``transmit()`` the background thread keeps the sender dark for
  ``lead_s`` seconds, then switches state once per cell.
* For the screen-flash mode the Kivy overlay polls :attr:`is_bright` on every
  frame (60 fps) and paints the overlay white or black.
* For the Android torch mode an ``apply_light`` callback is invoked directly
  from the worker thread at every cell boundary.
* Absolute deadlines (``start + k * cell_s``) are used, so sleep jitter never
  accumulates over the transmission.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

from .light_encoder import EncodedLight, LightConfig, encode_message

log = logging.getLogger("echolink.light")


class LightTransmitter:
    """Flash an ``EncodedLight`` sequence in real time on a background thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._bright = False
        self._cell_index = -1
        self._total_cells = 0
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._apply_light: Optional[Callable[[bool], None]] = None

    # ------------------------------------------------------------- properties
    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._active

    @property
    def is_bright(self) -> bool:
        return self._bright

    @property
    def cell_index(self) -> int:
        return self._cell_index

    @property
    def total_cells(self) -> int:
        return self._total_cells

    # -------------------------------------------------------------------- API
    def transmit(
        self,
        text: str,
        *,
        config: Optional[LightConfig] = None,
        apply_light: Optional[Callable[[bool], None]] = None,
        on_start: Optional[Callable[[EncodedLight], None]] = None,
        on_progress: Optional[Callable[[float], None]] = None,
        on_done: Optional[Callable[[EncodedLight, bool], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Start flashing ``text``.  Returns False if a transmission is running."""
        config = config or LightConfig()
        with self._lock:
            if self._active:
                return False
            self._active = True
            self._bright = False
            self._cell_index = -1
            self._total_cells = 0
            self._apply_light = apply_light
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._run,
                args=(text, config, on_start, on_progress, on_done, on_error),
                name="EchoLink-LightTX",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        """Stop flashing immediately (the dark state is restored by the worker)."""
        self._stop_event.set()

    # --------------------------------------------------------------- internals
    def _run(self, text, config, on_start, on_progress, on_done, on_error) -> None:
        encoded: Optional[EncodedLight] = None
        error: Optional[str] = None
        cancelled = False
        try:
            encoded = encode_message(text, config)
            with self._lock:
                self._total_cells = encoded.total_cells
            _call(on_start, encoded)

            stop_event = self._stop_event
            cell_s = config.cell_s
            total = encoded.total_cells
            self._set_light(False)

            # ---- dark lead-in -------------------------------------------------
            cancelled = stop_event.wait(config.lead_s)
            if not cancelled:
                start = time.monotonic()        # cell 0 starts now
                last_report = -1.0
                for k in range(total):
                    if stop_event.is_set():
                        cancelled = True
                        break
                    bright = bool(encoded.cells[k])
                    self._set_light(bright)
                    self._cell_index = k
                    now = time.monotonic()
                    if on_progress is not None and (now - last_report >= 0.05 or k == total - 1):
                        last_report = now
                        _call(on_progress, (k + 1) / float(total))
                    # Sleep until the absolute end time of this cell.
                    remaining = (start + (k + 1) * cell_s) - time.monotonic()
                    if remaining > 0.0:
                        if stop_event.wait(remaining):
                            cancelled = True
                            break
                if not cancelled:
                    _call(on_progress, 1.0)
        except ValueError as exc:
            error = str(exc)
        except Exception as exc:  # noqa: BLE001
            log.exception("Light transmission failed")
            error = f"Light transmission failed: {exc}"
        finally:
            self._set_light(False)
            self._cell_index = -1
            with self._lock:
                self._active = False
                self._thread = None
        if error is not None:
            _call(on_error, error)
        else:
            _call(on_done, encoded, cancelled)

    def _set_light(self, bright: bool) -> None:
        self._bright = bool(bright)
        callback = self._apply_light
        if callback is not None:
            try:
                callback(bool(bright))
            except Exception:
                log.exception("apply_light callback failed")


def _call(callback, *args) -> None:
    if callback is None:
        return
    try:
        callback(*args)
    except Exception:
        log.exception("LightTransmitter callback failed")
