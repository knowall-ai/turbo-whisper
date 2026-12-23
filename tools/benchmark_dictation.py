"""Measure local engine latency and transcript accuracy on synthetic audio."""

import argparse
import json
import re
import subprocess
import tempfile
import time
import wave
from importlib.resources import files
from pathlib import Path

from turbo_whisper.api import WhisperClient
from turbo_whisper.config import Config, Options
from turbo_whisper.live import LiveRecording

CORPUS = {
    "tuning": [
        "Please keep the first word and the last word.",
        "I am testing local voice dictation.",
        "The final marker is sunset.",
    ],
    "confirmation": [
        "Blue lanterns line the garden path.",
        "Send the complete message to the editor after a brief pause.",
        "The final marker is cedar.",
    ],
    "continuous": [
        "First we open the notebook and describe the weather outside. "
        "Next we list the materials needed to build a wooden bookshelf. "
        "The shelf needs careful measurements and a smooth painted finish. "
        "Now we record another sentence to check that the middle is preserved. "
        "There is still more to say before this recording is complete. "
        "We must keep every sentence instead of returning only a short summary. "
        "Finally the last marker is sunset."
    ],
}
CORPUS["minute"] = [CORPUS["continuous"][0] + " " + CORPUS["continuous"][0]]


def generate(root, synthesizer, case):
    root.mkdir(parents=True, exist_ok=True)
    for name, sentences in CORPUS.items():
        if name != case:
            continue
        target = root / f"{name}.wav"
        if target.exists():
            continue
        frames = []
        for index, text in enumerate(sentences):
            source = root / f"{name}-{index}-source.wav"
            converted = root / f"{name}-{index}.wav"
            subprocess.run(
                [synthesizer, "-w", str(source), "-s", "155", text],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    str(source),
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    str(converted),
                ],
                check=True,
            )
            with wave.open(str(converted)) as audio:
                frames.append(audio.readframes(audio.getnframes()))
            if index < len(sentences) - 1:
                frames.append(b"\0\0" * 16000)  # Known one-second phrase pause.
        with wave.open(str(target), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(b"".join(frames))


def words(text):
    return re.findall(r"\w+", text.lower())


def word_errors(reference, hypothesis):
    previous = list(range(len(hypothesis) + 1))
    for i, expected in enumerate(reference, 1):
        row = [i]
        for j, actual in enumerate(hypothesis, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (expected != actual)))
        previous = row
    return previous[-1]


def measure(client, wav, expected, live):
    import io

    with wave.open(io.BytesIO(wav)) as source:
        if source.getparams()[:3] != (1, 2, 16000):
            raise ValueError("Expected 16 kHz mono PCM16")
        samples = source.readframes(source.getnframes())
    duration = len(samples) / 32000
    started = time.monotonic()
    recording = LiveRecording(client, client.config) if live else None
    if recording:
        for i in range(0, len(samples), 512):
            chunk = samples[i : i + 512]
            deadline = started + (i + len(chunk)) / 32000
            time.sleep(max(0, deadline - time.monotonic()))
            recording.feed(chunk)
    released = time.monotonic()
    text = recording.result(wav) if recording else client.transcribe_sync(wav)
    latency = time.monotonic() - released
    reference = words(expected)
    # The bundled sample may be spelled out or transcribed with digits.
    normalized = [{"one": "1", "two": "2", "three": "3"}.get(w, w) for w in words(text)]
    errors = word_errors(reference, normalized)
    return {
        "mode": "live" if live else "batch",
        "audio_seconds": round(duration, 3),
        "release_to_text_ms": round(latency * 1000, 1),
        "word_errors": errors,
        "reference_words": len(reference),
        "word_error_rate": round(errors / len(reference), 4),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Local faster-whisper directory")
    parser.add_argument("--case", choices=["sample", *CORPUS], default="sample")
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--mode", choices=["batch", "live", "both"], default="both")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    if args.case == "sample":
        wav = files("turbo_whisper").joinpath("test-phrase.wav").read_bytes()
        expected = "testing 1 2 3"
    else:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate(root, "espeak-ng", args.case)
            wav = (root / f"{args.case}.wav").read_bytes()
        expected = " ".join(CORPUS[args.case])
    for mode in ("batch", "live"):
        if args.mode not in (mode, "both"):
            continue
        config = Config(options=Options(transcription_backend="local", local_model=args.model))
        client = WhisperClient(config)
        for run in range(args.runs):
            metrics = measure(client, wav, expected, mode == "live")
            print(json.dumps({"case": args.case, "run": run + 1, **metrics}), flush=True)


if __name__ == "__main__":
    main()
