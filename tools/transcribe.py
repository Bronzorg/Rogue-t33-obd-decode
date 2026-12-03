#!/usr/bin/env python3
"""Transcribe a voice memo with word timestamps (faster-whisper) and write
<audio>.words.csv (start_s,end_s,word) and <audio>.txt (segments).

    .venv-audio/bin/python tools/transcribe.py "audio/memo.m4a" [--model small.en]
"""
import argparse
import csv
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from faster_whisper import WhisperModel

ap = argparse.ArgumentParser()
ap.add_argument("audio")
ap.add_argument("--model", default="small.en")
ap.add_argument("--outdir", default="reports")
a = ap.parse_args()


def load_audio(path: str) -> np.ndarray:
    """16 kHz mono float32. Uses macOS `afconvert` (or ffmpeg elsewhere) so we
    don't depend on PyAV, whose API changes have broken faster-whisper."""
    with tempfile.TemporaryDirectory() as d:
        wav = str(Path(d) / "a.wav")
        try:
            subprocess.run(["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", path, wav],
                           check=True, capture_output=True)
        except FileNotFoundError:
            subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-ar", "16000", "-ac", "1", wav],
                           check=True)
        with wave.open(wav) as w:
            pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return pcm.astype(np.float32) / 32768.0


try:
    model = WhisperModel(a.model, device="mps", compute_type="float16")
except Exception:
    model = WhisperModel(a.model, device="cpu", compute_type="int8")
segments, info = model.transcribe(load_audio(a.audio), word_timestamps=True, vad_filter=False)
stem = Path(a.outdir) / Path(a.audio).stem.replace(" ", "_")
with open(f"{stem}.words.csv", "w", newline="") as wf, open(f"{stem}.txt", "w") as tf:
    w = csv.writer(wf)
    w.writerow(["start_s", "end_s", "word"])
    for s in segments:
        tf.write(f"[{s.start:7.2f} - {s.end:7.2f}] {s.text.strip()}\n")
        print(f"[{s.start:7.2f}] {s.text.strip()}", flush=True)
        for wd in s.words or []:
            w.writerow([f"{wd.start:.2f}", f"{wd.end:.2f}", wd.word.strip()])
print(f"duration {info.duration:.1f}s; wrote {stem}.txt and {stem}.words.csv")
