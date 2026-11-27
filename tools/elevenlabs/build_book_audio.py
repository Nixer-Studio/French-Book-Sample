#!/usr/bin/env python3
"""
Regenerate every audio asset of the interactive French book with ElevenLabs.

What it does
- Reads the CONTENT JSON embedded in index.html (root) and app/index.html.
- Generates one MP3 per sentence, quiz sentence and word, using
  /text-to-speech/{voice}/with-timestamps so each word's highlight timing
  (t0/t1) and the sentence duration come from the real audio.
- Generates the song (vocals + instrumental) with the ElevenLabs music API.
- Writes app/audio/<name>.mp3, embeds all clips as data URIs in the root
  index.html (AUD map), and rewrites CONTENT in both pages.

Uses only the Python standard library. Reads ELEVENLABS_API_KEY from the
environment; nothing secret is written to disk.

Usage (from the repo root):
  export ELEVENLABS_API_KEY=...
  python3 tools/elevenlabs/build_book_audio.py            # everything
  python3 tools/elevenlabs/build_book_audio.py --skip-music
"""

import argparse
import base64
import concurrent.futures as cf
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.elevenlabs.io/v1"
VOICE_ID = "axUVfgrTmmMuyerJowoV"  # "Claire - French Female" (fr, standard)
MODEL = "eleven_multilingual_v2"
FORMAT = "mp3_44100_128"
VOICE_SETTINGS = {"stability": 0.55, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True}
SONG_MS = 42000

ROOT = Path(__file__).resolve().parents[2]
ROOT_HTML = ROOT / "index.html"
APP_HTML = ROOT / "app" / "index.html"
AUDIO_DIR = ROOT / "app" / "audio"


def api_key() -> str:
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        sys.exit("ELEVENLABS_API_KEY is not set.")
    return key


def _post(path: str, body: dict, accept: str, timeout: int) -> bytes:
    """POST with retry on 429 (concurrency / rate limit) and 5xx."""
    for attempt in range(8):
        req = urllib.request.Request(API + path, data=json.dumps(body).encode("utf-8"), method="POST")
        req.add_header("xi-api-key", api_key())
        req.add_header("Content-Type", "application/json")
        req.add_header("Accept", accept)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "replace")
            if err.code in (429, 500, 502, 503) and attempt < 7:
                time.sleep(3 + attempt * 3)
                continue
            raise RuntimeError(f"ElevenLabs error {err.code} on {path}: {detail}")
    raise RuntimeError("unreachable")


def post_json(path: str, body: dict) -> dict:
    return json.loads(_post(path, body, "application/json", 300))


def post_bytes(path: str, body: dict) -> bytes:
    return _post(path, body, "audio/mpeg", 600)


# ---------- CONTENT extraction / writing ----------

def extract_content(html: str):
    start_marker = "const CONTENT="
    i = html.index(start_marker) + len(start_marker)
    obj, end = json.JSONDecoder().raw_decode(html, i)
    return obj, i, end


def replace_content(html: str, content: dict) -> str:
    _, i, end = extract_content(html)
    payload = json.dumps(content, ensure_ascii=False, separators=(", ", ": "))
    return html[:i] + payload + html[end:]


# ---------- job collection ----------

def collect_jobs(content: dict):
    """Return dict: audio_name -> text, for speech clips (not the song)."""
    jobs = {}
    for page in content["pages"]:
        for s in page.get("sentences", []):
            jobs[s["audio"]] = s["text"]
        quiz = page.get("quiz")
        if quiz:
            for q in quiz.get("choose", []):
                jobs[q["audio"]] = q["full"]
    word_text = {}
    for key, name in content["words"].items():
        word_text.setdefault(name, key)  # first key wins (e.g. "a" for w_a)
    for name, text in word_text.items():
        jobs[name] = text
    return jobs


def song_lines(content: dict):
    lines = []
    for page in content["pages"]:
        if "song" in page:
            ids = page["song"]["lines"]
            by_id = {s["id"]: s["text"] for s in page["sentences"]}
            lines = [by_id[i] for i in ids]
    return lines


# ---------- timing ----------

def chunk_spans(text: str):
    """Split text into whitespace chunks; attach punctuation-only chunks to the previous one."""
    spans = [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    merged = []
    for a, b in spans:
        chunk = text[a:b]
        if merged and re.fullmatch(r"[\W_]+", chunk):
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def word_timings(text: str, words: list, alignment: dict):
    starts = alignment["character_start_times_seconds"]
    ends = alignment["character_end_times_seconds"]
    spans = chunk_spans(text)
    if len(spans) != len(words):
        raise ValueError(f"word count mismatch for {text!r}: {len(spans)} chunks vs {len(words)} words")
    out = []
    for w, (a, b) in zip(words, spans):
        t0 = starts[a]
        t1 = ends[b - 1]
        out.append((round(t0, 3), round(t1, 3)))
    dur = round(ends[-1] + 0.12, 3)
    return out, dur


# ---------- generation ----------

def gen_speech(name: str, text: str):
    body = {
        "text": text,
        "model_id": MODEL,
        "language_code": "fr",
        "voice_settings": VOICE_SETTINGS,
    }
    data = post_json(f"/text-to-speech/{VOICE_ID}/with-timestamps?output_format={FORMAT}", body)
    audio = base64.b64decode(data["audio_base64"])
    return name, audio, data["alignment"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-music", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    args = ap.parse_args()

    root_html = ROOT_HTML.read_text(encoding="utf-8")
    app_html = APP_HTML.read_text(encoding="utf-8")
    content, _, _ = extract_content(root_html)
    app_content, _, _ = extract_content(app_html)

    jobs = collect_jobs(content)
    print(f"{len(jobs)} speech clips to generate", flush=True)

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    audio_bytes = {}
    alignments = {}

    with cf.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(gen_speech, n, t) for n, t in jobs.items()]
        for fut in cf.as_completed(futures):
            name, audio, align = fut.result()
            audio_bytes[name] = audio
            alignments[name] = align
            print(f"  ok {name}", flush=True)

    # Word timings for every sentence (from the real alignment).
    all_sentences = []
    for page in content["pages"]:
        for s in page.get("sentences", []):
            all_sentences.append(s)
    for s in all_sentences:
        align = alignments[s["audio"]]
        timings, dur = word_timings(s["text"], s["words"], align)
        for w, (t0, t1) in zip(s["words"], timings):
            w["t0"], w["t1"] = t0, t1
        s["dur"] = dur
        s["voice"] = "claire"

    # Song
    if not args.skip_music:
        lines = song_lines(content)
        lyrics = "\n".join(lines)
        print("Generating song (vocals)...", flush=True)
        vocal = post_bytes(f"/music?output_format={FORMAT}", {
            "prompt": "A cheerful, simple French children's song, gentle pop melody, "
                      "bright acoustic guitar and light percussion, clear female vocals sung in French. "
                      "Lyrics:\n" + lyrics,
            "music_length_ms": SONG_MS,
        })
        print("Generating song (instrumental)...", flush=True)
        instr = post_bytes(f"/music?output_format={FORMAT}", {
            "prompt": "A cheerful, simple children's song instrumental, gentle pop melody, "
                      "bright acoustic guitar and light percussion, no vocals.",
            "music_length_ms": SONG_MS,
            "force_instrumental": True,
        })
        audio_bytes["song_full"] = vocal
        audio_bytes["song_instrumental"] = instr

    # Write files
    for name, data in audio_bytes.items():
        (AUDIO_DIR / f"{name}.mp3").write_bytes(data)
    print(f"Wrote {len(audio_bytes)} files to {AUDIO_DIR}", flush=True)

    # Update CONTENT in both pages (song timing kept as placeholder unless measured)
    for page in content["pages"]:
        if "song" in page:
            page["song"]["placeholder"] = True
            page["song"]["dur"] = SONG_MS / 1000
    content_json_ok = True

    new_root = replace_content(root_html, content)
    new_app = replace_content(app_html, content)

    # Embed all clips into root AUD map
    aud = {name: "data:audio/mpeg;base64," + base64.b64encode(data).decode("ascii")
           for name, data in sorted(audio_bytes.items())}
    aud_json = json.dumps(aud, ensure_ascii=False, separators=(", ", ": "))
    new_root, n = re.subn(r"const AUD=\{.*?\};window\.ASSET=",
                          lambda m: "const AUD=" + aud_json + ";window.ASSET=",
                          new_root, count=1, flags=re.S)
    if n != 1:
        sys.exit("Could not locate AUD map in root index.html")

    ROOT_HTML.write_text(new_root, encoding="utf-8")
    APP_HTML.write_text(new_app, encoding="utf-8")
    print("Updated index.html and app/index.html", flush=True)


if __name__ == "__main__":
    main()
