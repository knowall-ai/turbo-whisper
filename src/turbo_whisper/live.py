"""Serialize complete, pause-delimited phrases without dropping captured audio."""

import io
import threading
import wave

import numpy as np

from .api import WhisperAPIError
from .local import whisper_language


class PhraseTranscriber:
    # Endpoint hints only: quiet audio is retained and is always flushed on stop.
    PAUSE_SECONDS = 0.6
    QUIET_RMS = 0.004

    def __init__(
        self, client, sample_rate, channels, on_phrase, on_complete, on_error, language="en"
    ):
        self.client = client
        self.sample_rate = sample_rate
        self.channels = channels
        self.on_phrase = on_phrase
        self.on_complete = on_complete
        self.on_error = on_error
        self._condition = threading.Condition()
        self._pending = bytearray()
        self._boundary = 0
        self._quiet_frames = 0
        self._has_sound = False
        self._finished = False
        self._cancelled = threading.Event()
        self._busy = False
        self._set_language(language)
        self._text = []
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _set_language(self, language):
        base = whisper_language(language)
        self._separator = "" if base in ("ja", "zh", "yue", "th") else " "

    def start(self):
        self.thread.start()

    def feed(self, pcm):
        # Called by the capture thread; never infer, type or wait here.
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
        quiet = float(np.sqrt(np.mean(samples * samples))) < self.QUIET_RMS
        with self._condition:
            if self._cancelled.is_set() or self._finished:
                return
            if not self._pending:
                self._condition.notify()
            self._pending.extend(pcm)
            if quiet:
                self._quiet_frames += len(pcm) // (2 * self.channels)
                if self._has_sound and self._quiet_frames >= self.sample_rate * self.PAUSE_SECONDS:
                    # If inference is busy, coalesce endpoints into one pending
                    # phrase. There is one worker and no queue of stale snapshots.
                    self._boundary = len(self._pending)
                    self._has_sound = False
                    self._condition.notify()
            else:
                self._has_sound = True
                self._quiet_frames = 0

    def finish(self):
        with self._condition:
            self._finished = True
            self._condition.notify()

    def cancel(self):
        with self._condition:
            self._cancelled.set()
            self._pending.clear()
            self._text.clear()
            self._condition.notify()
            return self._busy

    def _wav(self, pcm):
        output = io.BytesIO()
        with wave.open(output, "wb") as audio:
            audio.setparams((self.channels, 2, self.sample_rate, 0, "NONE", "not compressed"))
            audio.writeframes(pcm)
        return output.getvalue()

    def _run(self):
        try:
            self._transcribe()
        except Exception as exc:
            with self._condition:
                self._finished = True
                self._busy = False
                self._pending.clear()
                self._text.clear()
                if not self._cancelled.is_set():
                    self.on_error(
                        str(exc)
                        if isinstance(exc, WhisperAPIError)
                        else "Local live transcription failed"
                    )
        finally:
            # Drop the adapter promptly even if a callback references the worker.
            self.client = None

    def _transcribe(self):
        with self._condition:
            # No native work for a failed microphone start.
            self._condition.wait_for(
                lambda: self._pending or self._finished or self._cancelled.is_set()
            )
            if self._cancelled.is_set():
                return
            self._busy = True
        self.client.prepare()
        while True:
            with self._condition:
                self._busy = False
                self._condition.wait_for(
                    lambda: self._cancelled.is_set() or self._finished or self._boundary
                )
                if self._cancelled.is_set():
                    return
                length = len(self._pending) if self._finished else self._boundary
                pcm = bytes(self._pending[:length])
                del self._pending[:length]
                self._boundary = 0
                finished = self._finished
                # Skip only digital silence after an already recognised phrase.
                infer = bool(pcm) and not (finished and self._text and not any(pcm))
                self._busy = infer
            text = ""
            if infer:
                text = self.client.transcribe_sync(
                    self._wav(pcm), cancelled=self._cancelled, on_language=self._set_language
                ).strip()
            with self._condition:
                self._busy = False
                if self._cancelled.is_set():
                    return
                if text:
                    self._text.append(self._separator + text if self._text else text)
                    self.on_phrase(text)
                if finished:
                    self.on_complete("".join(self._text))
                    return


class LiveRecording:
    """Hold inferred phrases privately and deliver the joined text after release."""

    def __init__(self, client, config):
        self.frames = 0
        self.text = ""
        self.error = None
        self.client = client
        self.worker = PhraseTranscriber(
            client.live_backend(),
            config.sample_rate,
            config.channels,
            lambda phrase: None,
            self._complete,
            self._fail,
            config.language,
        )
        self.worker.start()

    def _complete(self, text):
        self.text = text

    def _fail(self, error):
        self.error = error

    def result(self, wav):
        # Defensively forward any final WAV samples missed by frame callbacks.
        try:
            self._flush(wav)
        except Exception:
            self.cancel()
            raise
        self.worker.thread.join(timeout=max(120, 2 * self.frames / self.worker.sample_rate))
        if self.worker.thread.is_alive():
            self.cancel()
            raise WhisperAPIError("Live transcription timed out. Please retry.")
        if self.error:
            raise WhisperAPIError(self.error)
        return self.text

    def _flush(self, wav):
        with wave.open(io.BytesIO(wav), "rb") as source:
            source.setpos(self.frames)
            tail = source.readframes(source.getnframes() - self.frames)
            if tail:
                self.worker.feed(tail)
        self.worker.finish()

    def feed(self, pcm):
        self.frames += len(pcm) // (2 * self.worker.channels)
        self.worker.feed(pcm)

    def cancel(self):
        backend = self.worker.client
        if self.worker.cancel() and backend is not None:
            self.client.retire_live(backend, self.worker.thread)
        self.text = ""
