"""Optional in-process Whisper inference; audio never falls back to an API."""

import io
import threading
from pathlib import Path

from .api import WhisperAPIError
from .config import Config


def whisper_language(language: str) -> str | None:
    """Map regional settings to the base language code accepted by faster-whisper."""
    code = language.strip().lower().replace("_", "-").split("-")[0]
    return None if code in ("", "auto") else code


class LocalWhisperClient:
    def __init__(self, config: Config):
        self.config = config
        self._model = None
        self._model_settings = None
        self._lock = threading.Lock()

    def transcribe_sync(self, audio_data: bytes, *, cancelled=None, on_language=None) -> str:
        if not audio_data:
            raise WhisperAPIError("No audio was recorded")
        # Serialize model loading and inference.
        with self._lock:
            if cancelled is not None and cancelled.is_set():
                return ""
            self._load_model()
            if cancelled is not None and cancelled.is_set():
                return ""
            try:
                language = whisper_language(self.config.language)
                segments, info = self._model.transcribe(
                    io.BytesIO(audio_data),
                    language=language,
                    beam_size=5,
                    vad_filter=True,
                )
                if on_language is not None and not language:
                    on_language(info.language)
                # faster-whisper performs inference while this generator is consumed.
                parts = []
                for segment in segments:
                    if cancelled is not None and cancelled.is_set():
                        return ""
                    parts.append(segment.text)
                return "".join(parts).strip()
            except Exception as exc:
                raise WhisperAPIError(
                    "Local transcription failed. Check the recording and model/device settings."
                ) from exc

    def prepare(self):
        with self._lock:
            self._load_model()

    def _load_model(self):
        settings = (
            self.config.options.local_model.strip(),
            self.config.options.local_device,
            self.config.options.local_compute_type,
            True,
        )
        model_name, device, compute_type, files_only = settings
        folder = Path(model_name).expanduser()
        if not model_name or not (folder / "tokenizer.json").is_file():
            raise WhisperAPIError("Choose a local model folder containing tokenizer.json")
        if device not in {"cpu", "cuda", "auto"}:
            raise WhisperAPIError("Local device must be cpu, cuda, or auto")
        try:
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise WhisperAPIError(
                "Local transcription needs faster-whisper. From the project folder, run: "
                "uv run --with-requirements requirements-local.txt turbo-whisper"
            ) from exc
        if self._model_settings != settings:
            # Release the old model before loading another, limiting peak RAM/VRAM.
            self._model = None
            self._model_settings = None
            try:
                self._model = WhisperModel(
                    str(folder.resolve()),
                    device=device,
                    compute_type=compute_type,
                    local_files_only=files_only,
                )
            except Exception as exc:
                raise WhisperAPIError(
                    "Could not load the local model. Check its name or folder, cached files, "
                    "and device/precision settings. "
                    "Downloads are disabled."
                ) from exc
            self._model_settings = settings
