#!/usr/bin/env python3
"""
ElevenLabs studio helper: voices, text-to-speech, and music generation.

Uses only the Python standard library. The API key is read from the
ELEVENLABS_API_KEY environment variable and is never written to disk.

Examples:
  export ELEVENLABS_API_KEY=...            # set in your shell, not in files
  python3 elevenlabs_studio.py voices
  python3 elevenlabs_studio.py tts --text "Bonjour, je m'appelle Léa." --out downloads/hello.mp3
  python3 elevenlabs_studio.py tts --file lesson.txt --voice-id <ID> --out downloads/lesson.mp3
  python3 elevenlabs_studio.py music --prompt "upbeat French pop, acoustic guitar" \
      --seconds 30 --out downloads/song.mp3
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

API = "https://api.elevenlabs.io/v1"
DEFAULT_TTS_MODEL = "eleven_multilingual_v2"  # supports French, Arabic, English, etc.
DEFAULT_FORMAT = "mp3_44100_128"


def api_key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        sys.exit("ELEVENLABS_API_KEY is not set. Export it in your shell first.")
    return key


def request(method: str, path: str, body: dict | None = None, accept: str = "application/json"):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method)
    req.add_header("xi-api-key", api_key())
    req.add_header("Accept", accept)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return resp.read()
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")
        sys.exit(f"ElevenLabs API error {err.code}: {detail}")


def cmd_voices(_args):
    data = json.loads(request("GET", "/voices"))
    for v in data.get("voices", []):
        labels = v.get("labels") or {}
        print(f"{v['voice_id']}  {v['name']:<24} {labels.get('language', ''):<8} {labels.get('gender', '')}")


def cmd_tts(args):
    text = args.text
    if args.file:
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    if not text:
        sys.exit("Provide --text or --file.")
    body = {
        "text": text,
        "model_id": args.model,
        "voice_settings": {
            "stability": args.stability,
            "similarity_boost": 0.75,
            "style": args.style,
            "use_speaker_boost": True,
        },
    }
    if args.language:
        body["language_code"] = args.language
    audio = request(
        "POST",
        f"/text-to-speech/{args.voice_id}?output_format={DEFAULT_FORMAT}",
        body,
        accept="audio/mpeg",
    )
    with open(args.out, "wb") as fh:
        fh.write(audio)
    print(f"Saved {len(audio)} bytes to {args.out}")


def cmd_music(args):
    body = {
        "prompt": args.prompt,
        "music_length_ms": args.seconds * 1000,
    }
    audio = request("POST", f"/music?output_format={DEFAULT_FORMAT}", body, accept="audio/mpeg")
    with open(args.out, "wb") as fh:
        fh.write(audio)
    print(f"Saved {len(audio)} bytes to {args.out}")


def build_parser():
    p = argparse.ArgumentParser(description="ElevenLabs voices, speech and music")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("voices", help="List available voices").set_defaults(fn=cmd_voices)

    t = sub.add_parser("tts", help="Text to speech")
    t.add_argument("--text")
    t.add_argument("--file", help="Read the text from a UTF-8 file")
    t.add_argument("--voice-id", default="JBFqnCBsd6RMkjVDRZzb", help="Default is a stock multilingual voice; run 'voices' to pick another")
    t.add_argument("--model", default=DEFAULT_TTS_MODEL)
    t.add_argument("--language", help="Optional ISO code such as fr, ar, en")
    t.add_argument("--stability", type=float, default=0.5)
    t.add_argument("--style", type=float, default=0.0)
    t.add_argument("--out", required=True)
    t.set_defaults(fn=cmd_tts)

    m = sub.add_parser("music", help="Generate a song or music track from a prompt")
    m.add_argument("--prompt", required=True)
    m.add_argument("--seconds", type=int, default=30, help="Length in seconds")
    m.add_argument("--out", required=True)
    m.set_defaults(fn=cmd_music)
    return p


if __name__ == "__main__":
    args = build_parser().parse_args()
    args.fn(args)
