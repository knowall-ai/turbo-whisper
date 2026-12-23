"""Audio recording functionality."""

import io
import subprocess
import sys
import threading
import wave

import numpy as np
import pyaudio

from .config import Config


def get_pipewire_sources() -> list[dict]:
    """Get PipeWire audio input sources with friendly names."""
    try:
        result = subprocess.run(
            ["pactl", "list", "sources"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode != 0:
            return []

        sources = []
        current = {}

        for line in result.stdout.splitlines():
            line = line.strip()
            if line.startswith("Source #"):
                if current and current.get("is_input"):
                    sources.append(current)
                current = {"id": line.split("#")[1]}
            elif line.startswith("Name:"):
                current["name"] = line.split(":", 1)[1].strip()
            elif line.startswith("Description:"):
                desc = line.split(":", 1)[1].strip()
                current["description"] = desc
                current["is_input"] = (
                    "alsa_input" in current.get("name", "") and "Monitor" not in desc
                )

        if current and current.get("is_input"):
            sources.append(current)

        return sources
    except Exception:
        return []


class AudioRecorder:
    """Records audio from microphone with level monitoring."""

    def __init__(self, config: Config):
        self.config = config
        self.audio = pyaudio.PyAudio()
        self.stream = None
        self.frames: list[bytes] = []
        self.is_recording = False
        self.level_callback = None
        self.frame_callback = None
        self._actual_sample_rate = config.sample_rate
        self._record_thread = None
        self.overflows = 0
        self._read_failed = False

    def get_input_devices(self) -> list[dict]:
        """Get list of available input devices."""
        # Try PipeWire first (Linux)
        if sys.platform.startswith("linux"):
            pw_sources = get_pipewire_sources()
            if pw_sources:
                return [
                    {
                        "index": src["id"],
                        "name": src["description"],
                        "pipewire_name": src["name"],
                        "channels": 2,
                        "sample_rate": 48000,
                    }
                    for src in pw_sources
                ]

        # Fallback to PyAudio
        devices = []
        for i in range(self.audio.get_device_count()):
            try:
                info = self.audio.get_device_info_by_index(i)
                if info["maxInputChannels"] > 0:
                    devices.append(
                        {
                            "index": i,
                            "name": info["name"],
                            "channels": info["maxInputChannels"],
                            "sample_rate": int(info["defaultSampleRate"]),
                        }
                    )
            except Exception:
                pass
        return devices

    def start(self, level_callback=None) -> None:
        """Start recording audio."""
        if self.is_recording:
            return

        self.level_callback = level_callback
        self.frames = []
        self.overflows = 0
        self._read_failed = False
        # Bound meter latency even for saved configurations with 1024-frame reads.
        self._read_size = self.config.chunk_size
        if level_callback:
            self._read_size = min(self._read_size, max(1, self.config.sample_rate * 16 // 1000))

        # Larger PortAudio buffers can batch reads for over 80 ms on PipeWire.
        self.stream = self.audio.open(
            format=pyaudio.paInt16,
            channels=self.config.channels,
            rate=self.config.sample_rate,
            input=True,
            frames_per_buffer=self._read_size,
        )

        self.is_recording = True
        self._record_thread = threading.Thread(target=self._record_loop, daemon=True)
        try:
            self._record_thread.start()
        except RuntimeError:
            self.is_recording = False
            self._record_thread = None
            self.stream.close()
            self.stream = None
            raise

    def _record_loop(self) -> None:
        """Recording loop."""
        while self.is_recording and self.stream:
            try:
                try:
                    data = self.stream.read(self._read_size, exception_on_overflow=True)
                except OSError as error:
                    if error.errno != pyaudio.paInputOverflowed:
                        raise
                    self.overflows += 1
                    continue
                self.frames.append(data)

                if self.frame_callback:
                    self.frame_callback(data)
                if self.level_callback:
                    # Calculate RMS in floating point so -32768 can't overflow.
                    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
                    self.level_callback(float(np.sqrt(np.mean(samples * samples))) / 32768.0)

            except Exception as e:
                self._read_failed = True
                print(f"Recording error: {e}")
                break

    def stop(self) -> bytes:
        """Stop recording and return WAV data."""
        self.is_recording = False

        if self._record_thread:
            self._record_thread.join(timeout=1.0)

        if self.stream:
            stream, self.stream = self.stream, None
            try:
                stream.stop_stream()
            finally:
                stream.close()
        if self._read_failed:
            raise OSError("Microphone stream interrupted")

        wav_buffer = io.BytesIO()
        with wave.open(wav_buffer, "wb") as wf:
            wf.setnchannels(self.config.channels)
            wf.setsampwidth(self.audio.get_sample_size(pyaudio.paInt16))
            wf.setframerate(self._actual_sample_rate)
            wf.writeframes(b"".join(self.frames))

        return wav_buffer.getvalue()

    def cleanup(self) -> None:
        """Clean up audio resources."""
        self.is_recording = False
        if self.stream:
            self.stream.close()
        self.audio.terminate()
