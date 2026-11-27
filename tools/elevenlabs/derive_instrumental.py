#!/usr/bin/env python3
"""
Make the "music only" track from the full song, so both tracks share the same music.

1. Isolate the voice from app/audio/song_full.mp3 with ElevenLabs audio isolation
   (cached under tools/elevenlabs/.cache, git-ignored).
2. Work out a soft mask per time-frequency bin where the isolated voice dominates,
   and attenuate those bins in the full song.
3. Write app/audio/song_instrumental.mp3 (same loudness as the full song).

Usage:
  export ELEVENLABS_API_KEY=...
  python3 tools/elevenlabs/derive_instrumental.py
Then rebuild the audio embeds:  python3 tools/elevenlabs/build_book_audio.py
"""

import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
FULL = ROOT / "app" / "audio" / "song_full.mp3"
OUT = ROOT / "app" / "audio" / "song_instrumental.mp3"
CACHE = Path(__file__).resolve().parent / ".cache"
VOCALS = CACHE / "song_vocals_iso.mp3"
SR = 44100
N_FFT, HOP = 2048, 512


def isolate_voice() -> Path:
    if VOCALS.exists():
        return VOCALS
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        sys.exit("ELEVENLABS_API_KEY is not set.")
    CACHE.mkdir(parents=True, exist_ok=True)
    cmd = ["curl", "-sS", "-X", "POST", "https://api.elevenlabs.io/v1/audio-isolation",
           "-H", f"xi-api-key: {key}", "-F", f"audio=@{FULL}", "-o", str(VOCALS), "-w", "%{http_code}"]
    for attempt in range(8):
        code = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
        if code == "200":
            return VOCALS
        time.sleep(5 + attempt * 5)
    sys.exit("Audio isolation failed after retries")


def pcm(path: Path) -> np.ndarray:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path),
                          "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"], capture_output=True).stdout
    return np.frombuffer(out, dtype=np.float32).astype(np.float64)


def stft(x, win):
    pad = np.concatenate([np.zeros(N_FFT // 2), x, np.zeros(N_FFT)])
    frames = [np.fft.rfft(pad[i:i + N_FFT] * win) for i in range(0, len(pad) - N_FFT, HOP)]
    return np.array(frames), len(pad)


def istft(spec, plen, length, win):
    out = np.zeros(plen)
    norm = np.zeros(plen)
    for k, fr in enumerate(spec):
        i = k * HOP
        out[i:i + N_FFT] += np.fft.irfft(fr, N_FFT) * win
        norm[i:i + N_FFT] += win ** 2
    out = out / np.maximum(norm, 1e-8)
    return out[N_FFT // 2:N_FFT // 2 + length]


def main():
    vocals_path = isolate_voice()
    full = pcm(FULL)
    voc = pcm(vocals_path)
    n = min(len(full), len(voc))
    full, voc = full[:n], voc[:n]

    win = np.hanning(N_FFT)
    F, plen = stft(full, win)
    V, _ = stft(voc, win)
    ratio = np.abs(V) / (np.abs(F) + 1e-9)
    mask = np.clip(1.0 - 1.2 * np.clip(ratio, 0, 1.5), 0.0, 1.0)
    mask = np.where(ratio > 0.35, mask, 1.0)
    inst = istft(F * mask, plen, n, win)
    inst *= np.sqrt(np.mean(full ** 2)) / max(np.sqrt(np.mean(inst ** 2)), 1e-9)

    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "inst.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes((np.clip(inst, -1, 1) * 32767).astype("<i2").tobytes())
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav),
                        "-c:a", "libmp3lame", "-b:a", "128k", str(OUT)], check=True)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
