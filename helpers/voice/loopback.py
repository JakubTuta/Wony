"""What the computer itself is playing (WASAPI loopback, Windows only).

Song recognition takes a few seconds of it (modules/shazam.py); meeting notes
record it for as long as the meeting runs (helpers/voice/recorder.py). Windows only
delivers loopback audio while something is playing: silence is a gap, not zeros.
"""
import time
import typing

import numpy as np

from helpers.core.logger import logger

_FRAMES = 512

# The last device that gave sound, to skip the scan next time.
_last_device: typing.Optional[str] = None


def _ordered_devices(p: typing.Any) -> typing.List[dict]:
    """The loopback devices, the likeliest to carry the sound first."""
    import pyaudiowpatch as pyaudio

    default = p.get_device_info_by_index(p.get_host_api_info_by_type(pyaudio.paWASAPI)["defaultOutputDevice"])

    def priority(device: dict) -> int:
        if _last_device and device["name"] == _last_device:
            return 0
        return 1 if default["name"] in device["name"] else 2

    return sorted(p.get_loopback_device_info_generator(), key=priority)


def _mono(data: bytes, channels: int) -> np.ndarray:
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    return samples.reshape(-1, channels).mean(axis=1) if channels > 1 else samples


def _open(p: typing.Any, device: dict, on_data: typing.Callable[[np.ndarray, int], None]) -> typing.Any:
    import pyaudiowpatch as pyaudio

    rate, channels = int(device["defaultSampleRate"]), device["maxInputChannels"]

    def callback(data: bytes, _count: int, _time: typing.Any, _status: typing.Any) -> tuple:
        on_data(_mono(data, channels), rate)
        return (data, pyaudio.paContinue)

    return p.open(
        format=pyaudio.paInt16, channels=channels, rate=rate, frames_per_buffer=_FRAMES,
        input=True, input_device_index=device["index"], stream_callback=callback,
    )


def record(seconds: float) -> typing.Optional[typing.Tuple[np.ndarray, int]]:
    """(samples, rate) of the first device with sound on it, None when there is
    none. Raises ImportError where loopback capture is not installed."""
    global _last_device
    import pyaudiowpatch as pyaudio

    with pyaudio.PyAudio() as p:
        for device in _ordered_devices(p):
            blocks: typing.List[np.ndarray] = []
            try:
                with _open(p, device, lambda block, _rate: blocks.append(block)):
                    time.sleep(seconds)
            except Exception as e:
                logger.log_error(str(e), f"loopback.record({device['name']})")
                continue
            if blocks:
                samples = np.concatenate(blocks)
                if np.abs(samples).max() >= 1e-4:
                    _last_device = device["name"]
                    return samples, int(device["defaultSampleRate"])
    return None


class Stream:
    """The default speaker's sound, handed to `on_data` as it plays.

    follow() reopens it when the user switches to another output device, such
    as plugging in headphones halfway through.
    """

    def __init__(self, on_data: typing.Callable[[np.ndarray, int], None]) -> None:
        self._on_data = on_data
        self._audio: typing.Any = None
        self._stream: typing.Any = None
        self._output: typing.Optional[str] = None
        self._open()

    def _open(self) -> None:
        import pyaudiowpatch as pyaudio

        from helpers.voice import portaudio

        self._output = portaudio.default_render_endpoint_id()
        # A new one each time: PortAudio lists the devices once, at its start.
        self._audio = pyaudio.PyAudio()
        try:
            default = self._audio.get_device_info_by_index(
                self._audio.get_host_api_info_by_type(pyaudio.paWASAPI)["defaultOutputDevice"]
            )
            loopbacks = list(self._audio.get_loopback_device_info_generator())
            device = next((d for d in loopbacks if default["name"] in d["name"]), None)
            if device is None:
                raise OSError("the default speaker has no loopback device")
            self._stream = _open(self._audio, device, self._on_data)
        except Exception:
            self.close()
            raise

    def follow(self) -> None:
        from helpers.voice import portaudio

        current = portaudio.default_render_endpoint_id()
        if self._stream is not None and (current is None or current == self._output):
            return
        self.close()
        try:
            self._open()
        except Exception as e:
            logger.log_error(str(e), "loopback.follow")  # tried again next time

    def close(self) -> None:
        stream, audio = self._stream, self._audio
        self._stream, self._audio = None, None
        for release in (getattr(stream, "close", None), getattr(audio, "terminate", None)):
            if release is not None:
                try:
                    release()
                except Exception:
                    pass
