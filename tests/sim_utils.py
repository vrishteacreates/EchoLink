"""Helpers shared by tests (and usable from scripts) to simulate hardware.

Nothing here is used by the application itself.  The simulators let the unit
tests verify the real encoders/decoders against realistic channel effects:
Gaussian noise, band-limiting, clock drift, camera frame timing, exposure
blur, automatic exposure and ambient light drift.
"""

from __future__ import annotations

import numpy as np


def simulate_camera(
    cells: np.ndarray,
    cell_s: float,
    lead_s: float,
    tail_s: float,
    *,
    fps: float = 30.0,
    exposure_s: float = 0.020,
    dark_level: float = 35.0,
    bright_level: float = 235.0,
    ambient: float = 30.0,
    noise_std: float = 2.0,
    auto_exposure_tau_s: float = 0.35,
    target_mean: float = 130.0,
    pre_roll_s: float = 0.5,
    ambient_drift: float = 12.0,
    t0: float = 0.0,
    rng: np.random.Generator | None = None,
    jitter_s: float = 0.002,
) -> tuple[np.ndarray, np.ndarray]:
    """Simulate a camera watching a screen that flashes ``cells``.

    Returns ``(times, brightness)`` where ``brightness`` is the mean luminance
    of the camera's region of interest (0-255 scale before auto-exposure).
    """
    rng = rng or np.random.default_rng(1234)
    cells = np.asarray(cells, dtype=bool)
    total = lead_s + cells.size * cell_s + tail_s
    duration = pre_roll_s + total + 0.4

    def true_level(t_rel: np.ndarray) -> np.ndarray:
        """Brightness of the sender's screen at times relative to transmission start."""
        level = np.full(t_rel.shape, dark_level, dtype=np.float64)
        inside = (t_rel >= lead_s) & (t_rel < lead_s + cells.size * cell_s)
        idx = np.floor((t_rel[inside] - lead_s) / cell_s).astype(int)
        idx = np.clip(idx, 0, cells.size - 1)
        level[inside] = np.where(cells[idx], bright_level, dark_level)
        return level

    # Frame capture times (centre of exposure) and slightly jittered arrival times.
    n_frames = int(duration * fps)
    capture = np.arange(n_frames) / fps
    arrival = capture + rng.normal(0.0, jitter_s, n_frames)
    arrival = np.maximum.accumulate(arrival)

    # Average true level over each exposure interval (a few sub-samples).
    sub = np.linspace(-0.5, 0.5, 7) * exposure_s
    t_rel = (capture[:, None] + sub[None, :]) - pre_roll_s
    raw = true_level(t_rel.ravel()).reshape(t_rel.shape).mean(axis=1)

    # Slow ambient drift (e.g. a lamp flickering / clouds).
    drift = ambient_drift * np.sin(2 * np.pi * capture / 7.0 + 0.3)
    measured_raw = raw + ambient + drift

    # Automatic exposure: a slow multiplicative gain that keeps the average
    # brightness near target_mean.  Metering is deliberately sluggish so the
    # loop does not oscillate; a real camera behaves similarly.
    gain = 1.0
    out = np.empty(n_frames, dtype=np.float64)
    smoothed = measured_raw[0] * gain
    dt = 1.0 / fps
    for i in range(n_frames):
        out[i] = gain * measured_raw[i] + rng.normal(0.0, noise_std)
        smoothed += 0.10 * (out[i] - smoothed)          # slow exposure metering
        desired_gain = target_mean / max(smoothed, 1.0)
        gain += (dt / max(auto_exposure_tau_s * 2.5, 0.2)) * (desired_gain - gain)
        gain = float(np.clip(gain, 0.05, 4.0))
    return arrival + t0, out


def add_sensor_noise(times: np.ndarray, values: np.ndarray, rng: np.random.Generator, sigma: float = 1.5, drift: float = 8.0) -> np.ndarray:
    """Add read noise and a slow drift to raw brightness samples."""
    t = np.asarray(times, dtype=np.float64)
    v = np.asarray(values, dtype=np.float64)
    span = max(t[-1] - t[0], 1e-6)
    return v + rng.normal(0, sigma, v.size) + drift * np.sin(2 * np.pi * (t - t[0]) / max(span * 1.3, 1.0))
