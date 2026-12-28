"""Android-specific integrations built on PyJNIus (python-for-android).

This module is imported lazily and ONLY on Android.  It contains real
platform code (no mocks):

* :func:`request_android_permissions` - runtime RECORD_AUDIO / CAMERA prompts.
* :class:`AndroidAudioRecord` - microphone capture with ``AudioRecord`` in a
  background thread, delivering 48 kHz mono float32 blocks.
* :class:`AndroidTorch` - flashlight on/off through ``CameraManager``.

STATUS: these code paths follow the official Android APIs and are included in
the Buildozer configuration, but they could not be executed on a physical
Android device while this project was assembled.  Treat Android support as
"implemented, needs on-device validation" - see README section "Android".
"""

from __future__ import annotations

import threading
from typing import Callable, List, Optional, Sequence

import numpy as np


# ---------------------------------------------------------------------------
# Runtime permissions
# ---------------------------------------------------------------------------
def permission_strings() -> dict:
    """Return the Android permission constants used by EchoLink."""
    from android.permissions import Permission  # type: ignore

    return {"audio": Permission.RECORD_AUDIO, "camera": Permission.CAMERA}


def request_android_permissions(permissions: Sequence[str], callback: Callable[[bool, List[str]], None]) -> None:
    """Request the given Android runtime permissions.

    ``callback(all_granted, denied_permissions)`` is invoked on the UI thread
    after the user answers.  When everything is already granted the callback
    runs immediately.
    """
    from android.permissions import check_permission, request_permissions  # type: ignore

    missing = [p for p in permissions if not check_permission(p)]
    if not missing:
        callback(True, [])
        return

    def _on_result(perms, grant_results):
        denied = [p for p, granted in zip(perms, grant_results) if not granted]
        callback(len(denied) == 0, denied)

    request_permissions(missing, callback=_on_result)


# ---------------------------------------------------------------------------
# Microphone via android.media.AudioRecord
# ---------------------------------------------------------------------------
class AndroidAudioRecord:
    """Capture mono PCM-16 audio with ``AudioRecord`` and emit float blocks.

    Parameters mirror the desktop receiver: ``on_block`` receives float32
    NumPy arrays in the range -1..1, ``sample_rate`` is 48000 and
    ``block_size`` is the number of frames per block (4800 = 100 ms).
    """

    def __init__(
        self,
        on_block: Callable[[np.ndarray], None],
        sample_rate: int = 48000,
        block_size: int = 4800,
        input_device: Optional[str] = None,
    ) -> None:
        self._on_block = on_block
        self._sample_rate = int(sample_rate)
        self._block_size = int(block_size)
        self._record = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        from jnius import autoclass  # type: ignore

        AudioRecord = autoclass("android.media.AudioRecord")
        AudioFormat = autoclass("android.media.AudioFormat")
        AudioSource = autoclass("android.media.MediaRecorder$AudioSource")

        channel = AudioFormat.CHANNEL_IN_MONO
        encoding = AudioFormat.ENCODING_PCM_16BIT
        min_bytes = int(AudioRecord.getMinBufferSize(self._sample_rate, channel, encoding))
        if min_bytes <= 0:
            raise RuntimeError("Android AudioRecord does not support 48 kHz mono PCM on this device.")
        buffer_bytes = max(min_bytes, self._block_size * 4)  # 2 bytes/sample, 2 blocks of slack

        record = AudioRecord(AudioSource.MIC, self._sample_rate, channel, encoding, buffer_bytes)
        state = int(record.getState())
        initialized = int(AudioRecord.STATE_INITIALIZED)
        if state != initialized:
            try:
                record.release()
            except Exception:
                pass
            raise RuntimeError(
                "Could not initialise the Android microphone (AudioRecord). "
                "Make sure microphone permission is granted and no other app is recording."
            )
        record.startRecording()
        if int(record.getRecordingState()) != int(AudioRecord.RECORDSTATE_RECORDING):
            try:
                record.release()
            except Exception:
                pass
            raise RuntimeError("Android microphone could not start recording.")

        self._record = record
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._thread_main, name="EchoLink-AndroidMic", daemon=True)
        self._thread.start()

    def _thread_main(self) -> None:
        record = self._record
        bytes_per_block = self._block_size * 2       # 16-bit samples
        # A Python bytearray is converted to a Java byte[] by PyJNIus; after
        # the call PyJNIus copies the Java array contents back into it.
        buffer = bytearray(bytes_per_block)
        try:
            while not self._stop_event.is_set():
                read_bytes = int(record.read(buffer, 0, bytes_per_block))
                if read_bytes < 0:
                    break                          # AudioRecord error code
                if read_bytes == 0:
                    continue
                pcm = np.frombuffer(bytes(buffer[:read_bytes]), dtype="<i2")
                self._on_block(pcm.astype(np.float32) / 32768.0)
        except Exception:
            import logging

            logging.getLogger("echolink.android").exception("Android microphone read failed")
        finally:
            try:
                record.stop()
            except Exception:
                pass

    def stop(self) -> None:
        self._stop_event.set()
        record = self._record
        if record is not None:
            try:
                record.stop()                  # unblocks a pending read()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        if record is not None:
            try:
                record.release()
            except Exception:
                pass
        self._record = None
        self._thread = None


# ---------------------------------------------------------------------------
# Flashlight via android.hardware.camera2.CameraManager
# ---------------------------------------------------------------------------
class AndroidTorch:
    """Simple on/off control of the rear LED flashlight (Camera2 API)."""

    def __init__(self) -> None:
        self._manager = None
        self._camera_id: Optional[str] = None
        self._error: Optional[str] = None
        try:
            from jnius import autoclass, cast  # type: ignore

            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            Context = autoclass("android.content.Context")
            CameraManager = autoclass("android.hardware.camera2.CameraManager")
            Characteristics = autoclass("android.hardware.camera2.CameraCharacteristics")

            manager = cast("android.hardware.camera2.CameraManager", activity.getSystemService(Context.CAMERA_SERVICE))
            self._manager = manager
            for camera_id in manager.getCameraIdList():
                info = manager.getCameraCharacteristics(camera_id)
                flash = info.get(Characteristics.FLASH_INFO_AVAILABLE)
                if flash is None:
                    continue
                try:
                    available = bool(cast("java.lang.Boolean", flash).booleanValue())
                except Exception:
                    available = bool(flash)
                if not available:
                    continue
                facing = info.get(Characteristics.LENS_FACING)
                # Prefer the back-facing camera (LENS_FACING_BACK == 1).
                if facing is not None and int(facing) == 1:
                    self._camera_id = str(camera_id)
                    break
                if self._camera_id is None:
                    self._camera_id = str(camera_id)
            if self._camera_id is None:
                self._error = "This device has no usable LED flashlight."
        except Exception as exc:  # noqa: BLE001
            self._error = f"Flashlight is not available: {exc}"

    @property
    def available(self) -> bool:
        return self._manager is not None and self._camera_id is not None

    @property
    def error(self) -> Optional[str]:
        return self._error

    def set(self, on: bool) -> None:
        """Switch the torch on or off.  Safe to call from any thread."""
        if not self.available:
            raise RuntimeError(self._error or "Flashlight is not available.")
        try:
            self._manager.setTorchMode(self._camera_id, bool(on))
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Could not switch the flashlight: {exc}") from exc
