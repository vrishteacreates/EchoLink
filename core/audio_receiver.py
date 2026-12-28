"""Microphone receiver: detect a sound transmission, decode it, report text.

Pipeline
--------
1.  The input stream delivers 100 ms blocks of mono float32 audio at 48 kHz
    (``python-sounddevice`` on desktop, Android ``AudioRecord`` through
    PyJNIus on Android).  The PortAudio callback only copies the block into a
    queue; ALL analysis happens in a worker thread so the GUI never freezes.
2.  An adaptive noise floor is tracked from the RMS level (dBFS) of quiet
    blocks.  A transmission starts when a block rises clearly above that floor.
    A short pre-roll buffer keeps up to 0.9 s of audio from before the trigger
    so the beginning of the preamble is never lost.
3.  While receiving, the worker periodically tries to decode the collected
    audio.  This usually succeeds before the speaker has even stopped, which
    keeps latency low.  When the level drops back to quiet (or after a generous
    timeout) a final decode is attempted (including the other bit rates).
4.  A successful frame raises ``on_message``.  A failed final decode raises
    ``on_error`` with an explanation (corrupted CRC, truncated frame, ...).
    After a completed capture the receiver stays quiet ("cooldown") until the
    level has settled, so automatic gain control noise cannot re-trigger it.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, List, Optional

import numpy as np

from .audio_decoder import (
    AudioDecodeResult,
    AudioDecoder,
    ERR_CRC,
    ERR_ENCODING,
    ERR_FRAMING,
    ERR_WEAK_SIGNAL,
)
from .audio_encoder import AudioConfig
from .audio_io import friendly_audio_error, resolve_device, sounddevice_module
from .errors import ReceiverError
from .paths import is_android

log = logging.getLogger("echolink.audio")

# Trigger margin above the noise floor (dB) for each sensitivity setting.
SENSITIVITY_MARGINS = {"low": 18.0, "normal": 12.0, "high": 8.0}
RELEASE_DROP_DB = 5.0          # hysteresis once a capture has started
PEAK_DROP_DB = 22.0            # ...or a large drop below the loudest block

HINTS = {
    ERR_CRC: "Try moving the devices closer, lowering the volume slightly or reducing background noise.",
    ERR_FRAMING: "Make sure the whole transmission played and both devices use the same bit rate.",
    ERR_WEAK_SIGNAL: "Increase the volume a little, move the microphone closer, or reduce background noise.",
    ERR_ENCODING: "The message was altered in transit; ask the sender to transmit it again.",
}


class AudioReceiver:
    """Background microphone listener with automatic transmission detection."""

    BLOCK_SECONDS = 0.1
    WARMUP_BLOCKS = 10          # first 1.0 s: let the microphone level settle
    PREROLL_BLOCKS = 9          # 0.9 s of audio kept before the trigger
    QUIET_BLOCKS = 5            # 0.5 s of quiet ends a capture
    SETTLE_SECONDS = 1.0        # after a capture, track a slow gain rise (see below)
    SETTLE_RISE_DB = 3.0        # max noise-floor rise per 100 ms block while settling
    MIN_ATTEMPT_SECONDS = 0.55  # do not try to decode before this much audio
    ATTEMPT_INTERVAL = 0.45     # seconds between early decode attempts
    MAX_CAPTURE_SECONDS = 31.0  # longest supported frame (512 bytes @ 150 bps) + margin

    def __init__(
        self,
        on_state: Optional[Callable[[str], None]] = None,
        on_level: Optional[Callable[[float], None]] = None,
        on_waveform: Optional[Callable[[List[float], float], None]] = None,
        on_message: Optional[Callable[[AudioDecodeResult], None]] = None,
        on_error: Optional[Callable[[ReceiverError], None]] = None,
    ) -> None:
        self.on_state = on_state
        self.on_level = on_level
        self.on_waveform = on_waveform
        self.on_message = on_message
        self.on_error = on_error

        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._running = False
        self._decoder: Optional[AudioDecoder] = None
        self._config = AudioConfig()
        self._trigger_margin = SENSITIVITY_MARGINS["normal"]
        self._try_other_rates = True
        self._input_device = None
        self._settle_until = 0.0

    # ------------------------------------------------------------------ API
    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def start(
        self,
        *,
        input_device: Optional[str] = None,
        config: Optional[AudioConfig] = None,
        sensitivity: str = "normal",
        try_other_rates: bool = True,
        on_state=None,
        on_level=None,
        on_waveform=None,
        on_message=None,
        on_error=None,
    ) -> bool:
        """Start listening.  Returns False if a listener is already active.

        Callback keyword arguments override the ones given to the constructor.
        """
        for name, value in (("on_state", on_state), ("on_level", on_level), ("on_waveform", on_waveform),
                            ("on_message", on_message), ("on_error", on_error)):
            if value is not None:
                setattr(self, name, value)

        with self._lock:
            if self._running:
                return False
            # If a previous stop is still winding down, give it a moment.
            old = self._thread
        if old is not None and old.is_alive():
            old.join(timeout=0.8)

        self._config = config or AudioConfig()
        self._decoder = AudioDecoder(self._config)
        self._trigger_margin = SENSITIVITY_MARGINS.get(str(sensitivity).lower(), SENSITIVITY_MARGINS["normal"])
        self._try_other_rates = bool(try_other_rates)
        self._input_device = input_device
        self._stop_event = threading.Event()
        with self._lock:
            self._running = True
            self._thread = threading.Thread(target=self._run, name="EchoLink-AudioRX", daemon=True)
            self._thread.start()
        return True

    def stop(self) -> None:
        """Ask the listener to stop (non-blocking).  'idle' is emitted when done."""
        self._stop_event.set()

    # ----------------------------------------------------------- worker thread
    def _run(self) -> None:
        cfg = self._config
        fs = cfg.sample_rate
        block_size = int(round(fs * self.BLOCK_SECONDS))
        audio_queue: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=300)
        stream = None
        android_input = None
        try:
            if is_android():
                from .android_bridge import AndroidAudioRecord  # lazy: only exists on Android

                android_input = AndroidAudioRecord(
                    on_block=lambda block: _put_drop_oldest(audio_queue, block),
                    sample_rate=fs,
                    block_size=block_size,
                    input_device=self._input_device,
                )
                android_input.start()
            else:
                stream = self._open_stream(audio_queue, block_size)
        except Exception as exc:  # noqa: BLE001 - report every startup failure
            message = str(exc) if isinstance(exc, RuntimeError) else friendly_audio_error(exc, "input")
            self._cleanup(stream, android_input)
            with self._lock:
                self._running = False
            self._emit(self.on_error, ReceiverError(message, "device"))
            self._emit(self.on_state, "idle")
            return

        self._emit(self.on_state, "listening")
        decoder = self._decoder
        try:
            self._loop(audio_queue, decoder, fs)
        finally:
            self._cleanup(stream, android_input)
            with self._lock:
                self._running = False
            self._emit(self.on_state, "idle")

    def _open_stream(self, audio_queue: "queue.Queue[np.ndarray]", block_size: int):
        """Open a mono InputStream at 48 kHz, falling back to the device rate."""
        sd = sounddevice_module()
        if sd is None:
            raise RuntimeError("The 'sounddevice' package is not installed. Run: pip install sounddevice")
        target_rate = self._config.sample_rate
        primary = resolve_device(self._input_device, "input")
        automatic = self._input_device in (None, "", "default", "Default", "System default", "Automatic", "automatic")
        # In automatic mode the preferred (raw WDM-KS) microphone is tried
        # first; if it cannot be opened, fall back to the PortAudio default.
        devices_to_try: List[Optional[int]] = [primary]
        if (automatic or primary is None) and None not in devices_to_try:
            devices_to_try.append(None)

        last_exc: Optional[Exception] = None
        for device in devices_to_try:
            try:
                info = sd.query_devices(device, "input")
                native_rate = int(round(float(info.get("default_samplerate", target_rate))))
            except Exception:
                native_rate = target_rate

            candidates = [(target_rate, 1)]
            if native_rate != target_rate:
                candidates.append((native_rate, 1))
            candidates += [(target_rate, 2)]
            if native_rate != target_rate:
                candidates.append((native_rate, 2))

            for rate, channels in candidates:
                ratio = target_rate / float(rate)

                def callback(indata, frames, time_info, status, _channels=channels, _ratio=ratio, _q=audio_queue):
                    # Runs in PortAudio's real-time thread: copy + resample only.
                    try:
                        if _channels == 1:
                            data = np.asarray(indata[:, 0], dtype=np.float32)
                        else:
                            data = np.asarray(indata.mean(axis=1), dtype=np.float32)
                        if abs(_ratio - 1.0) > 1e-9 and data.size > 1:
                            n_out = int(round(data.size * _ratio))
                            x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
                            x_old = np.linspace(0.0, 1.0, data.size, endpoint=False)
                            data = np.interp(x_new, x_old, data).astype(np.float32)
                        _put_drop_oldest(_q, data.copy())
                    except Exception:  # never raise inside the audio callback
                        pass

                try:
                    stream = sd.InputStream(
                        samplerate=rate,
                        channels=channels,
                        device=device,
                        dtype="float32",
                        blocksize=int(round(rate * self.BLOCK_SECONDS)),
                        callback=callback,
                    )
                    stream.start()
                    log.info("Listening on input device %r at %d Hz, %d channel(s)", device, rate, channels)
                    return stream
                except Exception as exc:  # try the next format candidate / device
                    last_exc = exc
        raise last_exc if last_exc is not None else RuntimeError("Could not open the microphone.")

    def _loop(self, audio_queue: "queue.Queue[np.ndarray]", decoder: Optional[AudioDecoder], fs: int) -> None:
        """Capture state machine (runs in the worker thread).

        Two level measurements are made for every 100 ms block:

        * ``rms_db`` - full-band level, shown on the level meter / waveform.
        * ``band_db`` - level inside 800-2800 Hz, where the two FSK tones live.
          Ambient room noise (fans, traffic, hum) is mostly low-frequency, so
          the tone band typically has 15-25 dB *more* signal-to-noise ratio
          than the full band.  Triggering and the adaptive noise floor use
          ``band_db``, which makes reception much more reliable in a normal
          room without making the receiver twitchy.
        """
        stop_event = self._stop_event
        self._armed = True
        self._settle_until = 0.0
        noise_floor: Optional[float] = None
        preroll: "deque[np.ndarray]" = deque(maxlen=self.PREROLL_BLOCKS)
        active = False
        chunks: List[np.ndarray] = []
        active_samples = 0
        quiet_blocks = 0
        last_attempt = 0.0
        capture_started = 0.0
        peak_db = -120.0
        blocks_seen = 0
        release_margin = max(3.0, self._trigger_margin - RELEASE_DROP_DB)

        while not stop_event.is_set():
            try:
                block = audio_queue.get(timeout=0.12)
            except queue.Empty:
                continue
            if stop_event.is_set():
                break

            rms_db, wave = analyze_block(block)
            band_db = band_level_db(block, fs)
            self._emit(self.on_level, rms_db)
            self._emit(self.on_waveform, wave, rms_db)

            if noise_floor is None:
                noise_floor = band_db

            now = time.monotonic()
            blocks_seen += 1

            if not active:
                preroll.append(block)
                if blocks_seen <= self.WARMUP_BLOCKS:
                    # Some microphones (especially raw WDM-KS endpoints) need
                    # a moment to settle after the stream opens - the level
                    # can start very low and rise over the first second.  Let
                    # the noise floor follow quickly and do not trigger yet.
                    noise_floor += 0.5 * (band_db - noise_floor)
                    continue
                if now < self._settle_until:
                    # After a capture the microphone gain (AGC) often pushes
                    # the room noise up for a moment.  Track that rise so it
                    # cannot trigger a false capture - but move the floor by
                    # at most SETTLE_RISE_DB per block, so a real signal
                    # (much stronger than AGC noise) still triggers at once.
                    rise = band_db - noise_floor
                    if rise > 0.0:
                        noise_floor += min(0.25 * rise, self.SETTLE_RISE_DB)
                else:
                    # Adapt the noise floor: fast when it gets quieter, slow
                    # when ambient noise rises gradually.
                    alpha = 0.15 if band_db < noise_floor else 0.02
                    noise_floor += alpha * (band_db - noise_floor)
                if not self._armed:
                    if band_db <= noise_floor + release_margin:
                        self._armed = True
                    continue
                if band_db > noise_floor + self._trigger_margin:
                    log.info("Sound trigger: band %.1f dB, noise floor %.1f dB", band_db, noise_floor)
                    active = True
                    chunks = list(preroll)
                    active_samples = int(sum(c.size for c in chunks))
                    quiet_blocks = 0
                    last_attempt = now
                    capture_started = now
                    peak_db = band_db
                    self._emit(self.on_state, "receiving")
                continue

            # ---- actively capturing a suspected transmission ----------------
            chunks.append(block)
            active_samples += int(block.size)
            peak_db = max(peak_db, band_db)
            # A block is quiet when it is close to the noise floor OR far below
            # the loudest block of this capture (robust against mic AGC pump).
            # The capture only ends after QUIET_BLOCKS *consecutive* quiet blocks.
            quiet_threshold = max(noise_floor + release_margin, peak_db - PEAK_DROP_DB)
            if band_db < quiet_threshold:
                quiet_blocks += 1
            else:
                quiet_blocks = 0
            duration = active_samples / float(fs)

            # Early decode attempts while the transmission is still arriving:
            # short messages finish before the speaker goes silent.
            if duration >= self.MIN_ATTEMPT_SECONDS and (now - last_attempt) >= self.ATTEMPT_INTERVAL:
                last_attempt = now
                buffer = np.concatenate(chunks)
                result = decoder.decode(buffer, try_other_rates=False)
                if result.ok:
                    self._on_success(result, "decoding")
                    active = False
                    # The rest of this transmission is probably still playing:
                    # wait until it stops before listening for a new one.
                    self._reset_after_capture(preroll, wait_for_quiet=True)
                    continue

            final = quiet_blocks >= self.QUIET_BLOCKS or (now - capture_started) >= self.MAX_CAPTURE_SECONDS
            if not final:
                continue

            self._emit(self.on_state, "decoding")
            buffer = np.concatenate(chunks)
            result = decoder.decode(buffer, try_other_rates=self._try_other_rates)
            if result.ok:
                log.info("Decoded sound message: %d bit/s, %.1f s captured, confidence %.2f, repaired bits %d",
                         result.bit_rate, duration, result.confidence, result.repaired_bits)
                self._on_success(result, None)
            else:
                log.info("Sound decode failed: %s (%.1f s captured)", result.error_code, duration)
                hint = HINTS.get(result.error_code, "")
                message = result.error_message + (f" {hint}" if hint else "")
                self._emit(self.on_error, ReceiverError(message, result.error_code))
                self._emit(self.on_state, "listening")
            active = False
            self._reset_after_capture(preroll)

    # -------------------------------------------------------------- helpers
    def _reset_after_capture(self, preroll: "deque[np.ndarray]", wait_for_quiet: bool = False) -> None:
        """Cooldown after a capture.

        ``wait_for_quiet`` is used when a message was decoded while the sound
        was still playing: stay disarmed until the level falls back to the
        noise floor, so the rest of that transmission cannot start a second
        capture.  Otherwise (the message finished, or nothing was found)
        listen again at once - a new sound that follows a false trigger is
        then not missed.  The settle time only limits how fast the noise
        floor may rise after a capture (microphone AGC noise).
        """
        self._armed = not wait_for_quiet
        self._settle_until = time.monotonic() + self.SETTLE_SECONDS
        preroll.clear()

    def _on_success(self, result: AudioDecodeResult, state: Optional[str]) -> None:
        if state:
            self._emit(self.on_state, state)
        self._emit(self.on_message, result)
        self._emit(self.on_state, "listening")

    def _cleanup(self, stream, android_input) -> None:
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if android_input is not None:
            try:
                android_input.stop()
            except Exception:
                pass

    @staticmethod
    def _emit(callback, *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            log.exception("AudioReceiver callback failed")


# ---------------------------------------------------------------------------
# Small module-level helpers (also used by tests)
# ---------------------------------------------------------------------------
def _put_drop_oldest(q: "queue.Queue[np.ndarray]", item: np.ndarray) -> None:
    """Put ``item`` into ``q``; if full, drop the oldest block and retry."""
    try:
        q.put_nowait(item)
    except queue.Full:
        try:
            q.get_nowait()
            q.put_nowait(item)
        except Exception:
            pass


# Frequency band that contains the EchoLink FSK tones (1200 Hz and 2200 Hz).
TONE_BAND_LOW_HZ = 800.0
TONE_BAND_HIGH_HZ = 2800.0


def band_level_db(
    block: np.ndarray,
    sample_rate: int = 48000,
    low_hz: float = TONE_BAND_LOW_HZ,
    high_hz: float = TONE_BAND_HIGH_HZ,
) -> float:
    """RMS level (dBFS) of one audio block restricted to the FSK tone band.

    Computed with a single windowed FFT: the Hann window keeps strong
    low-frequency rumble from leaking into the band, and dividing by the
    window energy makes the result a true RMS level (a full-scale 1200 Hz or
    2200 Hz sine reads about -3 dBFS).
    """
    x = np.asarray(block, dtype=np.float64).ravel()
    n = x.size
    if n < 32:
        return -180.0
    window = np.hanning(n)
    spectrum = np.fft.rfft(x * window)
    freqs = np.fft.rfftfreq(n, d=1.0 / float(sample_rate))
    upper = min(float(high_hz), 0.45 * float(sample_rate))
    band = (freqs >= float(low_hz)) & (freqs <= upper)
    if not np.any(band):
        return -180.0
    power = 2.0 * float(np.sum(np.abs(spectrum[band]) ** 2)) / (n * float(np.sum(window ** 2)))
    return float(10.0 * np.log10(max(power, 1e-18)))


def analyze_block(block: np.ndarray, points: int = 64) -> tuple[float, List[float]]:
    """Return ``(rms_dbfs, waveform_points)`` for a 100 ms audio block.

    ``waveform_points`` keeps the largest-magnitude sample of ``points`` equal
    chunks, giving a lively waveform for the visualizer.
    """
    x = np.asarray(block, dtype=np.float32).ravel()
    if x.size == 0:
        return -180.0, [0.0] * points
    rms = float(np.sqrt(np.mean(x.astype(np.float64) ** 2)))
    rms_db = 20.0 * np.log10(max(rms, 1e-9))
    edges = np.linspace(0, x.size, points + 1).astype(int)
    wave: List[float] = []
    for a, b in zip(edges[:-1], edges[1:]):
        if b <= a:
            wave.append(0.0)
            continue
        chunk = x[a:b]
        wave.append(float(chunk[int(np.argmax(np.abs(chunk)))]))
    return float(rms_db), wave
