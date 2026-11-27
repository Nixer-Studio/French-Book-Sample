# French Book Sample – Unité 2 « La maison »

Interactive talking e-book prototype by Nixer Studio.

- `/` – book (original pages, tap-to-hear, quizzes, song, page flip; installable PWA, works offline)
- `/app/` – mobile-first PWA version
- `/downloads/` – APK, single-file offline HTML, EPUB3

Audio: generated with ElevenLabs (French voice "Claire"); word and sentence highlight timings come from the generated audio. Song (vocals and instrumental) is generated with ElevenLabs Music. Lyric line timing in the song is still approximate.

Regenerate audio: `ELEVENLABS_API_KEY=... python3 tools/elevenlabs/build_book_audio.py`
