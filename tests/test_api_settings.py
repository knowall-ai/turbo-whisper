"""Exercise the settings panel without a display, microphone, or live API."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from turbo_whisper.api import WhisperAPIError, WhisperClient
from turbo_whisper.config import Config
from turbo_whisper.main import QApplication, RecordingWindow


class APISettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.config = Config(api_key="saved", claude_integration=False)
        with patch.object(RecordingWindow, "_populate_mic_dropdown"):
            self.window = RecordingWindow(self.config)
        self.addCleanup(self.window.deleteLater)

    def wait_for_result(self):
        deadline = time.monotonic() + 3
        while not self.window.test_btn.isEnabled():
            self.assertLess(time.monotonic(), deadline, "Test button stayed disabled")
            self.app.processEvents()
            time.sleep(0.005)
        return self.window.test_result.text()

    def test_button_uses_unsaved_values_and_synthetic_wav(self):
        window = self.window
        window.api_url_input.setText(" https://test.example/transcribe ")
        window.key_visible_btn.click()
        window.api_key_input.setText("draft")
        window.key_visible_btn.click()
        window.model_input.setText("Systran/faster-whisper-base")
        with (
            patch.object(Config, "save") as save,
            patch.object(
                httpx.Client,
                "post",
                return_value=httpx.Response(200, json={"text": "Testing 1, 2, 3"}),
            ) as post,
        ):
            window.test_btn.click()
            self.assertFalse(window.test_btn.isEnabled())
            window.test_btn.click()
            self.assertIn("success", self.wait_for_result())
            post.assert_called_once()
            self.assertEqual(str(post.call_args.args[0]), "https://test.example/transcribe")
            request = post.call_args.kwargs
            self.assertEqual(request["headers"]["Authorization"], "Bearer draft")
            self.assertEqual(request["data"]["model"], "Systran/faster-whisper-base")
            self.assertTrue(request["files"]["file"][1].startswith(b"RIFF"))
            save.assert_not_called()
            self.assertEqual(self.config, Config(api_key="saved", claude_integration=False))
            window.save_btn.click()
            self.assertEqual(self.config.api_model, "Systran/faster-whisper-base")
            self.assertEqual(self.config.api_key, "draft")
            self.assertEqual(self.config.api_url, "https://test.example/transcribe")

    def test_errors_allow_retry_and_edits_clear_stale_results(self):
        window = self.window
        with patch.object(httpx.Client, "post") as post:
            post.return_value = httpx.Response(401)
            window.test_btn.click()
            self.assertIn("API key", self.wait_for_result())
            window.api_url_input.setText(self.config.api_url + "?retry=1")
            self.assertEqual(window.test_result.text(), "")
            post.return_value = httpx.Response(200, json={"text": ""})
            window.test_btn.click()
            self.assertIn("empty", self.wait_for_result())
            window.test_btn.click()
            window.model_input.setText("other")
            self.assertEqual(self.wait_for_result(), "")

    def test_bad_responses_are_actionable_and_do_not_echo_secrets(self):
        client = WhisperClient(self.config)
        for response, message in [
            (httpx.Response(200, text="saved"), "JSON"),
            (httpx.Response(200, json={"text": None}), "transcription"),
            (httpx.Response(404), "URL"),
            (httpx.ConnectTimeout("saved"), "timed out"),
            (httpx.RemoteProtocolError("saved"), "disconnected"),
        ]:
            with self.subTest(message=message), patch.object(httpx.Client, "post") as post:
                post.side_effect = [response]
                with self.assertRaisesRegex(WhisperAPIError, message) as error:
                    client.transcribe_sync(b"sample")
                self.assertNotIn("saved", str(error.exception))

    def test_missing_url(self):
        self.window.api_url_input.clear()
        self.window.test_btn.click()
        self.assertIn("URL", self.wait_for_result())

    def test_key_cannot_follow_a_change_of_host_scheme_or_port(self):
        window = self.window
        url = self.config.api_url
        with patch.object(httpx.Client, "post") as post, patch.object(Config, "save") as save:
            for dest in (
                "https://new.example/transcribe",
                url.replace("https:", "http:"),
                url.replace("/v1/", ":8080/v1/"),
            ):
                window.api_url_input.setText(dest)
                window.test_btn.click()
                self.assertIn("re-enter", self.wait_for_result())
                window.save_btn.click()
                self.assertEqual(self.config.api_url, url)
            post.assert_not_called()
            save.assert_not_called()
            window.key_visible_btn.click()
            window.api_key_input.setText(" saved ")
            window.test_btn.click()
            self.assertIn("re-enter", self.wait_for_result())
            post.assert_not_called()
            window.api_key_input.clear()
            post.return_value = httpx.Response(200, json={"text": "Test"})
            window.test_btn.click()
            self.assertIn("success", self.wait_for_result())
            self.assertNotIn("Authorization", post.call_args.kwargs["headers"])

    def test_blank_model_uses_default(self):
        self.window.model_input.clear()
        with patch.object(Config, "save"):
            self.window.save_btn.click()
        self.assertEqual(self.config.api_model, "whisper-1")


class ConfigTests(unittest.TestCase):
    def test_custom_model_round_trip_keeps_legacy_config_readable(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            with patch.object(Config, "get_config_path", return_value=path):
                config = Config(
                    api_url="https://test.example/transcribe",
                    api_key="draft",
                    api_model="custom",
                    store_recordings=False,
                    history=[{"text": "sample"}],
                )
                config.save()
                self.assertNotIn("api_model", json.loads(path.read_text()))
                self.assertEqual(Config.load(), config)
                with patch.object(Path, "write_text", side_effect=PermissionError):
                    config.save()  # Saving history must not rewrite the model.
                data = json.loads(path.read_text())
                data["api_url"] = "https://other.example/transcribe"
                path.write_text(json.dumps(data))
                self.assertEqual(Config.load().api_model, "whisper-1")
                config.api_model = "whisper-1"
                config.save()
                self.assertEqual(Config.load(), config)
                self.assertFalse(list(path.parent.glob("model-*.txt")))
