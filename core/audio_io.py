"""Audio device discovery and friendly error messages (desktop / sounddevice).

`python-sounddevice` (PortAudio) is used on Windows, Linux and macOS.  Android
uses its own native bridge (see ``core/android_bridge.py``) because PortAudio
is not available inside a standard Buildozer APK.
"""

from __future__ import annotations

import platform
from dataclasses import dataclass
from typing import List, Optional

from .paths import is_android


@dataclass(frozen=True)
class AudioDevice:
    """A single input or output device as shown in Settings."""

    index: int
    name: str
    channels: int
    default_samplerate: int
    hostapi: str = ""

    def label(self) -> str:
        """Name shown in Settings, including the audio API when not WASAPI."""
        api = self.hostapi.replace("Windows ", "").strip()
        if api and "wasapi" not in api.lower():
            return f"{self.name}  [{api}]"
        return self.name


def sounddevice_module():
    """Return the imported ``sounddevice`` module or ``None`` if unavailable."""
    if is_android():
        return None
    try:
        import sounddevice as sd  # imported lazily so Android never needs it
        return sd
    except Exception:
        return None


def _all_devices(kind: str) -> List[AudioDevice]:
    sd = sounddevice_module()
    if sd is None:
        return []
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    devices: List[AudioDevice] = []
    try:
        hostapis = sd.query_hostapis()
        for idx, info in enumerate(sd.query_devices()):
            channels = int(info.get(key, 0))
            if channels <= 0:
                continue
            api_index = int(info.get("hostapi", -1))
            api_name = hostapis[api_index]["name"] if 0 <= api_index < len(hostapis) else ""
            devices.append(
                AudioDevice(
                    index=idx,
                    name=str(info.get("name", f"Device {idx}")).strip(),
                    channels=channels,
                    default_samplerate=int(round(float(info.get("default_samplerate", 48000)))),
                    hostapi=str(api_name),
                )
            )
    except Exception:
        return []
    return devices


def _is_microphone_like(name: str) -> bool:
    low = name.lower()
    if "pc speaker" in low:
        return False
    return any(key in low for key in ("microphone", "mic", "stereo mix", "loopback", "what u hear"))


def list_devices(kind: str = "input") -> List[AudioDevice]:
    """List usable devices for Settings.

    Windows exposes the same physical device through MME, DirectSound, WASAPI
    and WDM-KS.  Only the endpoints that EchoLink can actually use reliably
    are listed (validated on Windows 11 with python-sounddevice / PortAudio):

    * **Output** devices: the MME ("Windows Multimedia") outputs.  EchoLink
      plays through a blocking-write stream from a worker thread.  PortAudio's
      WASAPI backend glitches when such a stream is written in several chunks
      and its callback streams cannot be started from a worker thread at all,
      while MME plays the same chunks glitch-free (with ~0.2 s latency, which
      is irrelevant for a slow modem signal).  The "Sound Mapper" duplicate is
      hidden.
    * **Input** devices: WASAPI entries plus the raw ``WDM-KS`` microphone
      endpoints.  WDM-KS capture bypasses the Windows audio "enhancements"
      (noise suppression, echo cancellation, automatic gain) that are meant
      for speech but distort modem tones.  On the test laptop the WASAPI
      capture of the built-in microphone array was unusable for data, while
      the raw WDM-KS endpoint worked perfectly, so both are offered.

    On other systems all devices are returned.
    """
    devices = _all_devices(kind)
    if platform.system() == "Windows":
        if kind == "output":
            mme = [d for d in devices if "mme" in d.hostapi.lower() and "sound mapper" not in d.name.lower()]
            if mme:
                return mme
            wasapi = [d for d in devices if "wasapi" in d.hostapi.lower()]
            return wasapi or devices
        wasapi = [d for d in devices if "wasapi" in d.hostapi.lower()]
        raw = [d for d in devices if "wdm-ks" in d.hostapi.lower() and _is_microphone_like(d.name)]
        if wasapi or raw:
            return wasapi + raw
    return devices


def _windows_auto_device(kind: str):
    """Pick a good default PortAudio device index on Windows.

    Output: the default MME speaker/headphones (see :func:`list_devices`).
    Input: the first raw WDM-KS microphone (if the driver exposes one), else
    the default WASAPI microphone, else ``None`` (PortAudio default).
    """
    sd = sounddevice_module()
    if sd is None:
        return None
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
    except Exception:
        return None

    def api_name(info) -> str:
        api_index = int(info.get("hostapi", -1))
        return str(hostapis[api_index].get("name", "")) if 0 <= api_index < len(hostapis) else ""

    if kind == "output":
        for wanted in ("MME", "Windows WASAPI"):
            for api in hostapis:
                if str(api.get("name", "")) == wanted:
                    dev = int(api.get("default_output_device", -1))
                    if dev >= 0:
                        return dev
        return None

    array_candidate = None
    mic_candidate = None
    for idx, info in enumerate(devices):
        if int(info.get("max_input_channels", 0)) <= 0:
            continue
        if "wdm-ks" not in api_name(info).lower():
            continue
        name = str(info.get("name", ""))
        low = name.lower()
        if "microphone" not in low or "stereo mix" in low or "pc speaker" in low:
            continue
        if "array" in low and array_candidate is None:
            array_candidate = idx
        elif mic_candidate is None:
            mic_candidate = idx
    if array_candidate is not None:
        return array_candidate
    if mic_candidate is not None:
        return mic_candidate
    for api in hostapis:
        if str(api.get("name", "")) == "Windows WASAPI":
            dev = int(api.get("default_input_device", -1))
            if dev >= 0:
                return dev
    return None


def auto_default_device(kind: str = "input"):
    """PortAudio index EchoLink uses when Settings is set to "Automatic"."""
    if platform.system() == "Windows":
        return _windows_auto_device(kind)
    return None


def resolve_device(selector: Optional[object], kind: str = "input"):
    """Resolve a Settings value to a PortAudio device index.

    * ``""`` / ``None`` / ``"automatic"`` -> :func:`auto_default_device`
      (the raw WDM-KS microphone and the MME speaker on Windows).
    * An integer or a string of digits is used as a PortAudio index.
    * Otherwise the value is matched against the labels/names shown in
      Settings (exact first, then case-insensitive substring).

    Unknown names fall back to the automatic choice, so unplugging a USB
    microphone never breaks startup.
    """
    if selector in (None, "", "default", "Default", "System default", "Automatic", "automatic"):
        return auto_default_device(kind)
    if isinstance(selector, int):
        return selector
    text = str(selector).strip()
    if text.isdigit():
        return int(text)
    devices = list_devices(kind)
    for dev in devices:
        if dev.label() == text or dev.name == text:
            return dev.index
    lowered = text.lower()
    for dev in devices:
        if lowered in dev.label().lower():
            return dev.index
    for dev in devices:
        if dev.name.lower() in lowered:
            return dev.index
    return auto_default_device(kind)


def _auto_label(kind: str) -> str:
    sd = sounddevice_module()
    if sd is None:
        return "System default"
    try:
        index = auto_default_device(kind)
        info = sd.query_devices(index, kind) if index is not None else sd.query_devices(kind=kind)
        return f"Automatic ({str(info['name']).strip()})"
    except Exception:
        return "Automatic"


def default_output_label() -> str:
    """Description of the output device used when Settings is "Automatic"."""
    return _auto_label("output")


def default_input_label() -> str:
    """Description of the input device used when Settings is "Automatic"."""
    return _auto_label("input")


# ---------------------------------------------------------------------------
# Error translation
# ---------------------------------------------------------------------------
_INPUT_HINT = "Check Windows Settings > Privacy & security > Microphone (or your system sound settings) and make sure no other app is using the microphone exclusively."
_OUTPUT_HINT = "Check Windows Settings > System > Sound and make sure a speaker or headphone is connected and not muted."


def friendly_audio_error(exc: BaseException, kind: str = "input") -> str:
    """Translate a PortAudio / OS exception into an actionable message."""
    raw = str(exc) or exc.__class__.__name__
    low = raw.lower()
    hint = _INPUT_HINT if kind == "input" else _OUTPUT_HINT
    what = "microphone" if kind == "input" else "speaker"
    if "no default" in low or "error querying device -1" in low or "invalid device" in low:
        return f"No {what} was found. Connect a device and check the selected device in Settings. {hint}"
    if "device unavailable" in low or "unavailable" in low or "busy" in low or "device is in use" in low:
        return f"The {what} is unavailable (it may be in use by another app or disconnected). {hint} (Details: {raw})"
    if "invalid sample rate" in low or "-9997" in low:
        return f"The {what} rejected the requested audio format. Try selecting another device in Settings. (Details: {raw})"
    if "invalid number of channels" in low or "-9998" in low:
        return f"The {what} does not support mono audio. Try another device in Settings. (Details: {raw})"
    if "access" in low or "permission" in low or "denied" in low:
        return f"Access to the {what} was denied. {hint} (Details: {raw})"
    return f"Could not use the {what}: {raw}. {hint}"
