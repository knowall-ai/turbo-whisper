"""Whisper API client - compatible with OpenAI API and faster-whisper-server."""

import asyncio
import threading

import httpx

from .config import Config


class WhisperAPIError(Exception):
    """Error communicating with Whisper API."""

    pass


class WhisperClient:
    """Client for OpenAI-compatible Whisper API."""

    def __init__(self, config: Config):
        self.config = config
        self._local_client = None
        self._client_lock = threading.Lock()
        self._retiring = set()

    def _offline(self):
        backend = self.config.options.transcription_backend
        if backend == "marker_error":
            raise WhisperAPIError(
                "Check the empty offline-only file beside options.json and profile permissions. "
                "No audio sent."
            )
        if backend == "whisper_cpp":
            from .whisper_cpp import WhisperCppClient

            return WhisperCppClient(self.config)
        if backend == "local":
            from .local import LocalWhisperClient

            # Reuse Cameron's synchronized client across consecutive recordings.
            with self._client_lock:
                if self._local_client is None:
                    self._local_client = LocalWhisperClient(self.config)
                return self._local_client
        raise WhisperAPIError(
            "Check option names in options.json and transcription_backend in both settings files. "
            "No audio sent."
        )

    def live_backend(self):
        """Bind one recording to one local adapter, even during cancellation."""
        if self.config.options.transcription_backend != "local":
            raise WhisperAPIError("Live transcription requires faster-whisper. No audio sent.")
        with self._client_lock:
            self._retiring = {thread for thread in self._retiring if thread.is_alive()}
            if len(self._retiring) >= 2:
                raise WhisperAPIError("Previous recordings are still cancelling. Please retry.")
        return self._offline()

    def retire_live(self, backend, thread):
        # Native model calls cannot be interrupted safely. Detach a busy adapter
        # so a new recording need not wait for its lock. Keep idle models warm.
        with self._client_lock:
            if self._local_client is backend:
                self._local_client = None
                self._retiring.add(thread)

    def _timeout(self) -> httpx.Timeout:
        """Build the request timeout.

        transcription_timeout applies to read/write so long recordings can finish,
        while connect/pool stay short so a wrong URL fails fast.
        """
        limit = self.config.options.transcription_timeout
        if type(limit) not in (int, float) or not 1 <= limit <= 600:
            limit = 30.0
        return httpx.Timeout(limit, connect=min(5.0, limit), pool=min(10.0, limit))

    async def transcribe(self, audio_data: bytes) -> str:
        """
        Send audio to Whisper API and return transcription.

        Args:
            audio_data: WAV audio data as bytes

        Returns:
            Transcribed text
        """
        if not self.config.uses_remote_api():
            return await asyncio.to_thread(self.transcribe_sync, audio_data)
        headers = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        files = {
            "file": ("audio.wav", audio_data, "audio/wav"),
        }

        data = {
            "model": self.config.api_model,
            "language": self.config.language,
            "response_format": "json",
            "prompt": "Use proper punctuation: commas, periods, question marks.",
        }

        try:
            async with httpx.AsyncClient(timeout=self._timeout()) as client:
                response = await client.post(
                    self.config.api_url,
                    headers=headers,
                    files=files,
                    data=data,
                )

                if response.status_code != 200:
                    raise WhisperAPIError(f"API returned {response.status_code}: {response.text}")

                result = response.json()
                return result.get("text", "").strip()

        except httpx.TimeoutException:
            raise WhisperAPIError("Request timed out")
        except httpx.RequestError as e:
            raise WhisperAPIError(f"Request failed: {e}")
        except Exception as e:
            raise WhisperAPIError(f"Unexpected error: {e}")

    def transcribe_sync(self, audio_data: bytes) -> str:
        """Synchronous version of transcribe."""
        if not self.config.uses_remote_api():
            return self._offline().transcribe_sync(audio_data)
        headers = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        files = {
            "file": ("audio.wav", audio_data, "audio/wav"),
        }

        data = {
            "model": self.config.api_model,
            "language": self.config.language,
            "response_format": "json",
            "prompt": "Use proper punctuation: commas, periods, question marks.",
        }

        try:
            url = httpx.URL(self.config.api_url)
            if url.scheme not in ("http", "https") or not url.host:
                raise WhisperAPIError("Enter a full HTTP or HTTPS API URL")
            with httpx.Client(timeout=self._timeout()) as client:
                response = client.post(
                    url,
                    headers=headers,
                    files=files,
                    data=data,
                )

                if response.status_code == 401:
                    raise WhisperAPIError("Unauthorized - check your API key in settings")
                elif response.status_code == 403:
                    raise WhisperAPIError("Access denied - check your API key permissions")
                elif response.status_code == 404:
                    raise WhisperAPIError("API endpoint not found - check your API URL")
                elif response.status_code >= 500:
                    raise WhisperAPIError("Server error - try again later")
                elif response.status_code != 200:
                    raise WhisperAPIError(f"API error ({response.status_code})")

                try:
                    result = response.json()
                except ValueError:
                    raise WhisperAPIError("Expected JSON - check the API URL") from None
                if not isinstance(result, dict) or not isinstance(result.get("text"), str):
                    raise WhisperAPIError("Missing transcription text - check the API URL")
                return result["text"].strip()

        except httpx.InvalidURL:
            raise WhisperAPIError("Invalid API URL") from None
        except httpx.ConnectTimeout:
            raise WhisperAPIError("Connection timed out - check the host and port") from None
        except httpx.TimeoutException:
            raise WhisperAPIError("Request timed out - server may be busy")
        except httpx.ConnectError:
            raise WhisperAPIError("Could not connect - check internet/API URL")
        except httpx.RemoteProtocolError:
            raise WhisperAPIError("Server disconnected - check the model and server logs") from None
        except (httpx.LocalProtocolError, UnicodeEncodeError):
            raise WhisperAPIError("Invalid request - check the URL and API key") from None
        except httpx.RequestError:
            raise WhisperAPIError("Connection failed - check the server") from None
