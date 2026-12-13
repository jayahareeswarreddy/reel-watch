---
name: reel-watch
description: Watch a reel or short video from its link (Instagram reel/post, TikTok, YouTube Shorts, X, or a local video file) and break it down. Use this whenever the user pastes an instagram.com/reel/, instagram.com/p/, tiktok.com or youtube.com/shorts link, or says "watch this", "look at this reel", "analyse this video", "how did they make this", or wants a reference reel turned into ideas for their own videos. Claude can't take video directly; this downloads it locally and turns it into labelled frame sheets, a hook close-up, a cut list, a timed transcript, on-screen text, speech pacing, loudness and beats, and the post's caption and stats. With several links it also writes a comparison table.
---

# Reel watch

`<skill dir>` is the folder this file is in. Everything runs locally: `yt-dlp` downloads, `ffmpeg` extracts the frames and the cuts, the site's own captions are used when it has them (YouTube), otherwise `faster-whisper` transcribes, and `rapidocr` reads on-screen text. The link is not sent to any other service (the Whisper and OCR model files are downloaded once, on first use).

## 1. Run it

```bash
python "<skill dir>/scripts/watch.py" "<link or path to a video file>"
```
It prints the path of `report.md`, which is written to `<system temp>/reel-watch/<id>/` (`%TEMP%` on Windows, `$TMPDIR` on macOS, usually `/tmp` on Linux). A 30-60 s reel takes about 1-2 minutes with the transcript and OCR on. `report.json` next to it holds the same data for scripts.

Options:

| Option | Use |
|---|---|
| `--model tiny\|base\|small\|medium\|large-v3\|turbo` | Transcription model. Default `base`. If a model fails (RAM, no network), it falls back to a smaller one automatically. |
| `--item 2` | Which video of an Instagram carousel post (the report says when a post has several) |
| `--out DIR` | Write the output to DIR instead of the temp folder |
| `--scene 0.2` | More sensitive cut detection, for soft transitions |
| `--no-transcript` | Skip the transcript, for music-only reels |
| `--no-ocr` | Skip reading on-screen text (faster) |
| `--whisper` | Transcribe with Whisper even when the site has captions |
| `--fresh` | Analyse again. Without it, a link or file analysed before (with the same or more options) returns its earlier report at once |
| `--clean` | After the report, delete the downloaded video and the raw frames (the report and sheets stay) |
| `--cookies-from-browser chrome` | Only if the run printed `LOGIN_WALL`, and only after the user says yes (see below) |

**If it prints `MISSING`:** install what it names, then rerun: `pip install yt-dlp Pillow numpy faster-whisper rapidocr onnxruntime`, plus [ffmpeg](https://ffmpeg.org/download.html) on the PATH. Ask the user before installing anything.

**If it prints `DOWNLOAD_FAILED` or `BAD_VIDEO`:** tell the user the reason it gives (geo block, removed post, no video in the post, unreadable file). Don't ask for cookies for these.

**If it prints `LOGIN_WALL`:** The site wanted a login. First look at the yt-dlp age it prints: Instagram changes often and older yt-dlp versions start failing with this error, so if it is more than a week or two old, offer the user `pip install -U yt-dlp` and rerun. If the latest version still hits the wall, ask the user whether to use their browser's cookies for that site (`--cookies-from-browser chrome`, or `edge`/`firefox`). They are read locally by yt-dlp and never shared. Never use cookies without asking. Private reels can't be fetched at all; say so.

## 2. Read everything
1. Read `report.md`.
2. Read **every** image the report lists. Don't analyse from the report alone: the images are the video.
   - `hook_1.jpg`: every 0.25 s of the first 2 s, in bigger tiles.
   - `timeline_*.jpg`: 0.5 s steps for the first 3 s, then 1 s.
   - `shots_*.jpg`: one frame per shot, labelled with its cut time.
   - `loudness.png`: loudness over time, with cuts in red and beats as blue ticks.
3. The **on-screen text** section is OCR, read every 1 s. Bare numbers (axis ticks) are already dropped. Check it against the frames before quoting it: OCR misreads stylised fonts.
4. The transcript line says where it came from: "the site's own captions" (exact, written by the creator), "auto-generated captions" (the site's speech recognition) or a Whisper model. Treat the transcript carefully. Whisper transcribes song lyrics as garbled sentences. If the text doesn't fit the visuals or reads like lyrics, call the audio "music (with vocals)" and don't quote it as narration.

## 3. The breakdown (write it like this)
- **One-line summary:** what the reel shows and why it works.
- **Hook (0-2 s):** exactly what is on screen and heard in the first two seconds, and why someone stops scrolling.
- **Beat by beat:** a timestamped list of what changes, from the timeline sheet: "0:09 tanh flattens; 0:14 cosh enters from the top-left...".
- **Edit and motion:**
  - the number of cuts and how long shots last (from the report);
  - whether it's one continuous shot or a cut-up edit;
  - camera moves (zoom, pan, axis rescale);
  - how the motion is paced.
- **Look:** background, palette (name the colours), typography, glow and texture, where on-screen text sits, the watermark, and the 9:16 safe areas.
- **Audio:** voiceover or music only (the post's track/artist when the report has them), loudness, tempo, how many cuts land on the beat compared with chance, speech pacing (first word, words per minute, pauses), and the transcript when it is real speech.
- **Text:** the on-screen text, the caption's structure, the hashtags and the call to action.
- **Numbers:** likes, comments and views from the report, when present.
- **What to borrow:** 3-5 concrete, transferable moves. If the user has their own video kit or skill (Manim, Remotion, a template), map each move onto it, for example "rescale the axes while the curve grows, in scene 5".

- **My remake:** one line on how the user could redo this reel in their own niche and voice: the same structure and technique, with original words, examples and visuals. If you don't know their niche, ask in one short question, or base it on what you already know about their content.

Be concrete and check claims against the frames. If something can't be seen in the frames (fine easing, exact transitions), say it is inferred.

## 4. Rules
- Study, don't copy. Don't re-upload or republish the downloaded video, its audio or its frames; they belong to the creator. Borrow techniques, not assets, characters or exact designs.
- One link at a time. Don't bulk-download a creator's feed (Instagram's terms discourage automated access).
- The downloads live in the system temp folder. Offer to delete `<system temp>/reel-watch/<id>/` when the user is done, or run with `--clean` when only the report is needed.
- When several links are pasted, pass them all to one run: `watch.py <link1> <link2> ...`. It downloads them one after another and prints `compare_<id>.md` last (hook, length, cuts per second, median shot, audio, words per minute, engagement). Read it with each report, and add the style column yourself from the frames. To compare earlier runs without downloading again: `watch.py --compare <report folder> <report folder>`.
