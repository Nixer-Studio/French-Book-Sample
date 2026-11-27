#!/usr/bin/env python3
"""
Sync the song lyrics to the sung vocal, so each lyric line lights up when it is sung.

- Transcribes app/audio/song_full.mp3 with ElevenLabs Speech-to-Text (word timestamps).
  The result is cached under tools/elevenlabs/.cache (git-ignored).
- Aligns the transcribed words to the lyric words with a full-sequence matcher,
  which copes with words the singer pronounces differently.
- Writes song.timing (per lyric line: t0, t1) and clears the placeholder flag in
  both index.html and app/index.html.

Usage:
  export ELEVENLABS_API_KEY=...
  python3 tools/elevenlabs/sync_song.py
"""

import difflib
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_book_audio import extract_content, replace_content  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ROOT_HTML = ROOT / "index.html"
APP_HTML = ROOT / "app" / "index.html"
SONG = ROOT / "app" / "audio" / "song_full.mp3"
CACHE = Path(__file__).resolve().parent / ".cache" / "song_stt.json"


def transcribe() -> list:
    if CACHE.exists():
        return json.loads(CACHE.read_text(encoding="utf-8"))
    key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not key:
        sys.exit("ELEVENLABS_API_KEY is not set.")
    cmd = ["curl", "-sS", "-X", "POST", "https://api.elevenlabs.io/v1/speech-to-text",
           "-H", f"xi-api-key: {key}", "-F", "model_id=scribe_v1", "-F", "language_code=fra",
           "-F", "timestamps_granularity=word", "-F", f"file=@{SONG}", "-w", "\n%{http_code}"]
    for attempt in range(8):
        out = subprocess.run(cmd, capture_output=True, text=True).stdout
        body, _, code = out.rpartition("\n")
        if code.strip() == "200":
            words = [w for w in json.loads(body)["words"] if w.get("type") == "word"]
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
            return words
        time.sleep(5 + attempt * 5)
    sys.exit("Speech-to-Text failed after retries")


def norm(t: str) -> str:
    return re.sub(r"[^a-zàâçéèêëîïôûùüÿñæœ]", "", t.lower())


def main():
    stt = transcribe()
    root = ROOT_HTML.read_text(encoding="utf-8")
    content, _, _ = extract_content(root)
    page = next(p for p in content["pages"] if "song" in p)
    by_id = {s["id"]: s["text"] for s in page["sentences"]}
    line_ids = page["song"]["lines"]
    lines = [by_id[i] for i in line_ids]

    lyr = []  # (line index, normalised word)
    for li, line in enumerate(lines):
        for w in line.split():
            lyr.append((li, norm(w)))
    sttn = [norm(w["text"]) for w in stt]
    sm = difflib.SequenceMatcher(None, [x[1] for x in lyr], sttn, autojunk=False)
    match = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("equal", "replace") and (i2 - i1) == (j2 - j1):
            for k in range(i2 - i1):
                match[i1 + k] = j1 + k
    known = sorted(match)

    def stt_index(i):
        if i in match:
            return match[i]
        prev = [k for k in known if k < i]
        nxt = [k for k in known if k > i]
        if prev and nxt:
            a, b = prev[-1], nxt[0]
            return match[a] + round((i - a) * (match[b] - match[a]) / (b - a))
        return match[prev[-1]] if prev else match[nxt[0]]

    spans = []
    for li in range(len(lines)):
        idxs = [i for i, (l, _) in enumerate(lyr) if l == li]
        s_idx = [stt_index(i) for i in idxs]
        t0 = stt[min(s_idx)]["start"]
        last = stt[max(s_idx)]["start"]
        spans.append((li, t0, last, sum(1 for i in idxs if i in match), len(idxs)))
        print(f"L{li + 1} {t0:.2f}..{last:.2f} matched {spans[-1][3]}/{spans[-1][4]} | {lines[li]}")

    timing = []
    for k, (li, t0, last, _m, _n) in enumerate(spans):
        t1 = last + 0.6
        if k + 1 < len(spans):
            t1 = min(t1, spans[k + 1][1] - 0.05)
        timing.append({"id": line_ids[li], "t0": round(t0, 2), "t1": round(t1, 2)})
    page["song"]["timing"] = timing
    page["song"]["placeholder"] = False
    page["song"]["dur"] = round(timing[-1]["t1"] + 1.0, 2)

    ROOT_HTML.write_text(replace_content(root, content), encoding="utf-8")
    app = APP_HTML.read_text(encoding="utf-8")
    ac, _, _ = extract_content(app)
    next(p for p in ac["pages"] if "song" in p)["song"] = page["song"]
    APP_HTML.write_text(replace_content(app, ac), encoding="utf-8")
    print("song timing written to index.html and app/index.html")


if __name__ == "__main__":
    main()
