from importlib.resources import files
from unittest.mock import Mock

from tools.benchmark_dictation import measure, word_errors


def test_word_errors_count_insertions_deletions_and_substitutions():
    assert word_errors(["a", "b"], ["a", "b", "c"]) == 1
    assert word_errors(["a", "b"], ["b"]) == 1
    assert word_errors(["a", "b"], ["a", "x"]) == 1


def test_measure_reports_numeric_metrics_without_transcript():
    wav = files("turbo_whisper").joinpath("test-phrase.wav").read_bytes()
    client = Mock()
    client.transcribe_sync.return_value = "Testing one, two, private"
    result = measure(client, wav, "testing 1 2 3", False)
    assert result["word_error_rate"] == 0.25
    assert result["release_to_text_ms"] >= 0
    assert "private" not in str(result)
