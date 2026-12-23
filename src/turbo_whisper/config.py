"""Configuration management for Turbo Whisper."""

import json
import os
import re
import stat
import tempfile
from dataclasses import dataclass, field, fields
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import TypedDict

_RECORDING_NAME = re.compile(r"[a-zA-Z0-9_-]+\.wav")


def _default_hotkey() -> list[str]:
    """Return platform-appropriate default hotkey."""
    import sys

    if sys.platform == "win32":
        # Alt+Space conflicts with Windows window menu
        # Ctrl+Shift+Space conflicts with various apps
        # Win+Shift+V conflicts with clipboard history
        return ["f8"]
    else:
        return ["alt", "space"]


class HistoryEntry(TypedDict, total=False):
    """A history entry with text, timestamp, and optional audio file."""

    text: str
    timestamp: str  # ISO format
    audio_file: str  # Filename (not full path) of WAV recording


@dataclass(frozen=True)
class Options:
    """Optional settings read from options.json, independent of legacy config saves."""

    transcription_backend: str = "api"
    local_model: str = ""
    rapid_recordings: bool = False
    live_transcription: bool = False
    local_device: str = "cpu"
    local_compute_type: str = "int8"
    # whisper.cpp supports CPU inference and optional GPU acceleration.
    whisper_cpp_binary: str = "whisper-cli"
    whisper_cpp_model: str = ""
    whisper_cpp_device: int = 0
    whisper_cpp_timeout: float = 120.0
    whisper_cpp_use_gpu: bool = False
    whisper_cpp_require_gpu: bool = False

    transcription_timeout: float = 30.0
    show_focused_window: bool = False
    push_to_talk: bool = False
    wayland_evdev: bool = False
    x11_grab: bool = False
    x11_paste_mode: bool = False
    x11_paste_hotkey: list[str] = field(default_factory=lambda: ["ctrl", "v"])

    @classmethod
    def load(cls, path: Path) -> "Options":
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            values = {}
        except (OSError, ValueError):
            return cls(transcription_backend="invalid")
        if not isinstance(values, dict):
            return cls(transcription_backend="invalid")
        # A misspelled backend must never turn an offline profile into an upload.
        known = {item.name for item in fields(cls)}
        missing_backend = "transcription_backend" not in values and any(
            key.startswith(("local_", "whisper_cpp_")) for key in values
        )
        if values.keys() - known or missing_backend:
            values = {key: value for key, value in values.items() if key in known}
            values["transcription_backend"] = "invalid"
        # Remember an offline choice separately from both settings files. A
        # missing or replaced options.json is not consent to upload recordings.
        marker = path.with_name("offline-only")
        backend = values.get("transcription_backend")
        try:
            try:
                info = marker.lstat()
            except FileNotFoundError:
                if backend not in ("local", "whisper_cpp"):
                    return cls(**values)
                # A managed profile can pre-provision the marker before becoming
                # read-only. Another instance can also win the first-start race.
                try:
                    with marker.open("xb"):
                        pass
                except FileExistsError:
                    pass
                info = marker.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size:
                values["transcription_backend"] = "marker_error"
            elif backend == "api":
                marker.unlink(missing_ok=True)
            elif backend is None:
                values["transcription_backend"] = "invalid"
        except OSError:
            values["transcription_backend"] = "marker_error"
        return cls(**values)


@dataclass
class Config:
    """Application configuration."""

    # API settings
    api_url: str = "https://whisper.weeksfamily.me/v1/audio/transcriptions"
    api_key: str = ""
    api_model: str = field(default="whisper-1", kw_only=True)

    # Hotkey settings (using pynput key names)
    # Default: F8 on Windows (Alt+Space conflicts with window menu)
    #          Alt+Space on Linux/macOS
    hotkey: list[str] = field(default_factory=_default_hotkey)

    # Audio settings
    sample_rate: int = 16000
    channels: int = 1
    chunk_size: int = 1024
    input_device_index: int | str | None = None  # None = system default, str for PipeWire source ID
    input_device_name: str = ""  # For display purposes

    # UI settings
    waveform_color: str = "#84cc16"  # KnowAll.ai lime green
    background_color: str = "#1a1a2e"
    window_width: int = 520
    window_height: int = 260  # Taller window for bigger waveform

    # Behavior
    auto_paste: bool = True
    copy_to_clipboard: bool = True
    language: str = "en"
    typing_delay_ms: int = 5  # Milliseconds between keystrokes (increase if terminal freezes)

    options: Options = field(default_factory=Options, kw_only=True)
    _unknown_fields: dict = field(default_factory=dict, kw_only=True, repr=False)

    # Claude Code integration
    claude_integration: bool = True  # Enable integration server for Claude Code
    claude_integration_port: int = 7878  # Port for integration HTTP server
    claude_wait_timeout: float = 30.0  # Max seconds to wait for Claude ready signal

    # History (recent transcriptions)
    history: list[HistoryEntry] = field(default_factory=list)
    history_max: int = 20
    store_recordings: bool = True  # Save audio files with transcriptions

    @staticmethod
    def recording_filename() -> str:
        return datetime.now().strftime("%Y-%m-%d_%H%M%S_%f.wav")

    def get_recordings_dir(self) -> Path:
        """Get the directory for storing audio recordings."""
        recordings_dir = self.get_config_path().parent / "recordings"
        recordings_dir.mkdir(parents=True, exist_ok=True)
        return recordings_dir

    def add_to_history(
        self, text: str, audio_file: str | None = None, *, keep_duplicates: bool = False
    ) -> None:
        """Commit the new history before deleting audio from displaced entries."""
        if not text or not text.strip():
            return
        previous = self.history
        entries = previous.copy()
        removed = []
        if not keep_duplicates:
            for i, item in enumerate(entries):
                if (item.get("text") if isinstance(item, dict) else item) == text:
                    removed.append(entries.pop(i))
                    break

        entry: HistoryEntry = {"text": text, "timestamp": datetime.now().isoformat()}
        if audio_file:
            entry["audio_file"] = audio_file
        entries.insert(0, entry)
        limit = max(0, self.history_max)
        removed.extend(entries[limit:])
        self.history = entries[:limit]
        try:
            # Write the cleanup intent before committing the new history. On
            # restart the saved history decides whether each WAV is still used.
            for item in removed:
                if isinstance(item, dict):
                    self._queue_audio_cleanup(item.get("audio_file"))
            self.save()
        except Exception:
            self.history = previous
            raise

    def _queue_audio_cleanup(self, name):
        if not isinstance(name, str) or not _RECORDING_NAME.fullmatch(name):
            return
        pending = self.get_config_path().with_name("pending-audio-cleanup")
        pending.mkdir(mode=0o700, parents=True, exist_ok=True)
        if pending.is_symlink():
            raise OSError("Invalid audio cleanup directory")
        try:
            with (pending / name).open("xb"):
                pass
        except FileExistsError:
            pass

    def _retry_audio_cleanup(self):
        """Only remove marked WAVs that committed history no longer references."""
        pending = self.get_config_path().with_name("pending-audio-cleanup")
        if not isinstance(self.history, list):
            return
        try:
            if pending.is_symlink() or not pending.is_dir():
                return
            markers = list(pending.iterdir())
        except OSError:
            return
        kept = {
            entry["audio_file"]
            for entry in self.history
            if isinstance(entry, dict) and isinstance(entry.get("audio_file"), str)
        }
        for marker in markers:
            if not _RECORDING_NAME.fullmatch(marker.name):
                continue
            try:
                if marker.is_symlink() or not marker.is_file() or marker.stat().st_size:
                    continue
                if marker.name not in kept:
                    (self.get_recordings_dir() / marker.name).unlink(missing_ok=True)
                marker.unlink()
            except OSError:
                continue  # Keep the marker for the next startup or successful save.

    @classmethod
    def get_config_path(cls) -> Path:
        """Get the configuration file path."""
        import sys

        if sys.platform == "win32":
            # Windows: use APPDATA
            config_dir = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        else:
            # Linux/macOS: use XDG_CONFIG_HOME
            config_dir = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
        return config_dir / "turbo-whisper" / "config.json"

    @classmethod
    def load(cls) -> "Config":
        """Load configuration from file or create default."""
        config_path = cls.get_config_path()

        options = Options.load(config_path.with_name("options.json"))
        if config_path.exists():
            try:
                with open(config_path) as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise TypeError("Expected a JSON object in config.json")
                # Migrate old string-based history to new format
                if "history" in data and data["history"]:
                    migrated = []
                    for entry in data["history"]:
                        if isinstance(entry, str):
                            # Old format: just a string
                            migrated.append({"text": entry, "timestamp": ""})
                        else:
                            # New format: dict with text and timestamp
                            migrated.append(entry)
                    data["history"] = migrated
                known = {item.name for item in fields(cls)} - {"options", "_unknown_fields"}
                config = cls(**{k: v for k, v in data.items() if k in known}, options=options)
                config._unknown_fields = {k: v for k, v in data.items() if k not in known}
            except (json.JSONDecodeError, TypeError) as e:
                print(f"Warning: Could not load config: {e}")
                return cls(options=options)

            if "api_model" not in data:
                config.api_model = config._saved_model()
            config._retry_audio_cleanup()
            return config

        return cls(options=options)

    def uses_remote_api(self) -> bool:
        # Never route a profile from a local-only fork to the default API.
        return self.options.transcription_backend == "api" and all(
            key == "transcription_backend" and value == "api"
            for key, value in self._unknown_fields.items()
            if key.strip().casefold().replace("-", "").replace("_", "") == "transcriptionbackend"
        )

    def _model_path(self) -> Path:
        # A previous version can change the URL independently. Scope the model
        # to its endpoint without storing a second copy of the URL or query.
        endpoint = sha256(self.api_url.encode("utf-8")).hexdigest()
        return self.get_config_path().with_name(f"model-{endpoint}.txt")

    def _saved_model(self) -> str:
        try:
            return self._model_path().read_text(encoding="utf-8").strip() or Config.api_model
        except (OSError, UnicodeError):
            return Config.api_model

    def save(self) -> None:
        """Save configuration to file."""
        config_path = self.get_config_path().resolve()
        config_path.parent.mkdir(parents=True, exist_ok=True)

        # Older releases discard the entire config on unknown JSON fields.
        # Keep their endpoint, credentials, history and privacy settings readable.
        data = {
            **self._unknown_fields,
            **{
                item.name: getattr(self, item.name)
                for item in fields(self)
                if item.name not in ("options", "_unknown_fields")
            },
        }
        model = data.pop("api_model")
        if model != self._saved_model():
            if model == Config.api_model:
                self._model_path().unlink(missing_ok=True)
            else:
                self._model_path().write_text(model, encoding="utf-8")
        temporary = None
        try:
            with tempfile.NamedTemporaryFile("w", dir=config_path.parent, delete=False) as output:
                temporary = Path(output.name)
                json.dump(data, output, indent=2)
                output.write("\n")
            os.replace(temporary, config_path)
            self._retry_audio_cleanup()
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
