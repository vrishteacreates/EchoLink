"""Play an encoded EchoLink message through the device's speaker.

* Windows / Linux / macOS: ``python-sounddevice`` (PortAudio).
* Android: Kivy's native audio backend (``SoundLoader``) plays a short WAV
  file written to the app's private folder.  This path is implemented but
  needs validation on real Android hardware (see README).

Callbacks are always invoked from the transmitter's worker thread.  The Kivy
UI wraps them with ``Clock.schedule_once`` so widget updates happen on the
main thread.
"""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from .audio_encoder import AudioConfig, EncodedAudio, encode_message, write_wav
from .audio_io import friendly_audio_error, resolve_device, sounddevice_module
from .paths import is_android, temp_dir

ProgressCb = Optional[Callable[[float], None]]


class AudioTransmitter:
    """Non-blocking FSK audio transmitter (one transmission at a time)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ API
    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._active

    def transmit(
        self,
        text: str,
        *,
        config: Optional[AudioConfig] = None,
        volume: float = 0.55,
        output_device: Optional[str] = None,
        on_start: Optional[Callable[[EncodedAudio], None]] = None,
        on_signal: Optional[Callable[[np.ndarray, EncodedAudio], None]] = None,
        on_progress: ProgressCb = None,
        on_done: Optional[Callable[[EncodedAudio, bool], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> bool:
        """Start transmitting ``text`` in a background thread.

        Returns False when a transmission is already running.  ``on_done`` is
        called with ``(encoded, cancelled)`` after the audio has finished (or
        was stopped).  ``on_error`` receives a human-readable message.
        """
        config = config or AudioConfig()
        with self._lock:
            if self._active:
                return False
            self._active = True
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._run,
                args=(text, config, float(volume), output_device, on_start, on_signal, on_progress, on_done, on_error),
                name="EchoLink-AudioTX",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        """Ask the running transmission to stop as soon as possible."""
        self._stop_event.set()

    # -------------------------------------------------------------- internals
    def _run(
        self,
        text: str,
        config: AudioConfig,
        volume: float,
        output_device: Optional[str],
        on_start,
        on_signal,
        on_progress,
        on_done,
        on_error,
    ) -> None:
        encoded: Optional[EncodedAudio] = None
        error: Optional[str] = None
        cancelled = False
        try:
            # Encoding is cheap (~few ms) but keep it in the worker thread so
            # the UI never blocks even for maximum-length messages.
            encoded = encode_message(text, config)
            safe_volume = float(np.clip(volume, 0.05, 0.92))
            samples = (encoded.samples * safe_volume).astype(np.float32)
            _call(on_start, encoded)
            _call(on_signal, encoded.samples, encoded)
            if is_android():
                cancelled = self._play_android(samples, config.sample_rate, on_progress)
            else:
                cancelled = self._play_desktop(samples, config.sample_rate, output_device, on_progress)
        except ValueError as exc:
            error = str(exc)
        except Exception as exc:  # PortAudioError, RuntimeError, OSError ...
            error = friendly_audio_error(exc, "output")
        finally:
            with self._lock:
                self._active = False
                self._thread = None
        if error is not None:
            _call(on_error, error)
        else:
            _call(on_done, encoded, cancelled)

    # How much audio is handed to PortAudio per blocking write call.  Smaller
    # chunks keep progress reporting smooth and make "Stop" react quickly.
    WRITE_CHUNK_SECONDS = 0.05
    AUTO_SELECTORS = (None, "", "default", "Default", "System default", "Automatic", "automatic")

    def _open_output_stream(self, sd, sample_rate: int, output_device):
        """Open a blocking-write mono OutputStream for the selected speaker.

        ``sd.play()`` is deliberately NOT used: on Windows, PortAudio's WASAPI
        callback streams fail to start when created from a worker thread
        ("WdmSyncIoctl ... Unanticipated host error"), while blocking-write
        streams open fine from any thread.  Playing from the worker thread
        keeps the Kivy UI responsive.
        """
        primary = resolve_device(output_device, "output")
        candidates = [primary]
        if output_device in self.AUTO_SELECTORS and primary is not None:
            # Automatic mode: if the preferred (WASAPI) endpoint cannot be
            # opened, fall back to whatever PortAudio considers the default.
            candidates.append(None)
        last_exc: Optional[Exception] = None
        for device in candidates:
            try:
                stream = sd.OutputStream(
                    samplerate=sample_rate,
                    channels=1,
                    dtype="float32",
                    device=device,
                    latency="high",   # larger buffers: fewer dropouts on laptops
                )
                stream.start()
                return stream
            except Exception as exc:  # try the next candidate
                last_exc = exc
        raise RuntimeError(str(last_exc) if last_exc is not None else "Could not open the speaker.")

    def _play_desktop(self, samples: np.ndarray, sample_rate: int, output_device, on_progress) -> bool:
        sd = sounddevice_module()
        if sd is None:
            raise RuntimeError("The 'sounddevice' package is not installed. Run: pip install sounddevice")
        total = int(len(samples))
        stop_event = self._stop_event
        if total == 0:
            _call(on_progress, 1.0)
            return False

        stream = None
        cancelled = False
        try:
            stream = self._open_output_stream(sd, sample_rate, output_device)
            chunk = max(1, int(round(sample_rate * self.WRITE_CHUNK_SECONDS)))
            pos = 0
            last_report = -1.0
            started = time.monotonic()
            while pos < total:
                if stop_event.is_set():
                    cancelled = True
                    break
                end = min(total, pos + chunk)
                # ``write`` blocks only while PortAudio's buffer is full, so the
                # loop naturally runs at playback speed.
                stream.write(np.ascontiguousarray(samples[pos:end], dtype=np.float32))
                pos = end
                now = time.monotonic()
                if on_progress is not None and now - last_report >= 0.05:
                    last_report = now
                    _call(on_progress, min(0.99, pos / float(total)))
                if now - started > total / float(sample_rate) + 8.0:
                    raise RuntimeError("Playback did not finish in time (the audio device may be stuck).")
            if cancelled:
                try:
                    stream.abort()   # discard buffered audio immediately
                except Exception:
                    pass
            else:
                # stop() waits for the buffered tail to be played, so the last
                # tones are not cut off when the loop ends.
                stream.stop()
        except Exception as exc:
            raise RuntimeError(str(exc)) from exc
        finally:
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        _call(on_progress, 1.0)
        return cancelled

    def _play_android(self, samples: np.ndarray, sample_rate: int, on_progress) -> bool:
        """Play through Kivy's Android audio backend (WAV + SoundLoader)."""
        from kivy.core.audio import SoundLoader  # imported only on Android

        wav_path = temp_dir() / f"echolink_tx_{uuid.uuid4().hex}.wav"
        write_wav(str(wav_path), samples, sample_rate)
        sound = None
        stop_event = self._stop_event
        duration = len(samples) / float(sample_rate)
        cancelled = False
        try:
            sound = SoundLoader.load(str(wav_path))
            if sound is None:
                raise RuntimeError("Android audio playback is not available on this device.")
            sound.volume = 1.0
            sound.play()
            started = time.monotonic()
            last_report = -1.0
            while True:
                now = time.monotonic()
                if stop_event.is_set():
                    sound.stop()
                    cancelled = True
                    break
                elapsed = now - started
                if on_progress is not None and now - last_report >= 0.05:
                    last_report = now
                    _call(on_progress, min(0.99, elapsed / max(duration, 1e-6)))
                pos = -1.0
                try:
                    pos = float(sound.get_pos())
                except Exception:
                    pos = -1.0
                state = str(getattr(sound, "state", "play"))
                if pos >= duration - 0.03:
                    break
                if state == "stop" and elapsed > 0.25:
                    break
                if elapsed > duration + 4.0:
                    break
                stop_event.wait(0.05)
        finally:
            try:
                if sound is not None:
                    sound.stop()
            except Exception:
                pass
            try:
                Path(wav_path).unlink(missing_ok=True)
            except OSError:
                pass
        _call(on_progress, 1.0)
        return cancelled


def _call(callback, *args, **kwargs) -> None:
    if callback is None:
        return
    try:
        callback(*args)
    except Exception:
        # A broken UI callback must never kill the audio worker thread.
        import logging

        logging.getLogger("echolink.audio").exception("Transmitter callback failed")
