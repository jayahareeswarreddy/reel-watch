---
name: reel-watch
description: Watch a reel or short video from its link (Instagram reel/post, TikTok, YouTube Shorts, X, or a local video file) and break it down. Use this whenever the user pastes an instagram.com/reel/, instagram.com/p/, tiktok.com or youtube.com/shorts link, or says "watch this", "look at this reel", "analyse this video", "how did they make this", or wants a reference reel turned into ideas for their own videos. Claude can't take video directly; this downloads it locally and turns it into labelled frame sheets, a cut list, a timed transcript and the post's caption and stats.
---

# Reel watch

`<skill dir>` is the folder this file is in. Everything runs locally: `yt-dlp` downloads, `ffmpeg` extracts the frames and the cuts, and `faster-whisper` transcribes. The link is not sent to any other service.

## 1. Run it

```bash
python "<skill dir>/scripts/watch.py" "<link or path to a video file>"
```
It prints the path of `report.md`, which is written to `<system temp>/reel-watch/<id>/` (`%TEMP%` on Windows, `$TMPDIR` on macOS, usually `/tmp` on Linux). A 30-60 s reel takes about 20-40 s.

Options:

| Option | Use |
|---|---|
| `--model tiny\|base\|small\|medium\|large-v3\|turbo` | Transcription model. Default `base`. If a model fails (RAM, no network), it falls back to a smaller one automatically. |
| `--item 2` | Which video of an Instagram carousel post (the report says when a post has several) |
| `--out DIR` | Write the output to DIR instead of the temp folder |
| `--scene 0.2` | More sensitive cut detection, for soft transitions |
| `--no-transcript` | Skip the transcript, for music-only reels |
| `--cookies-from-browser chrome` | Only if the run printed `LOGIN_WALL`, and only after the user says yes (see below) |

**If it prints `MISSING`:** install what it names, then rerun: `pip install yt-dlp Pillow numpy faster-whisper`, plus [ffmpeg](https://ffmpeg.org/download.html) on the PATH. Ask the user before installing anything.

**If it prints `DOWNLOAD_FAILED` or `BAD_VIDEO`:** tell the user the reason it gives (geo block, removed post, no video in the post, unreadable file). Don't ask for cookies for these.

**If it prints `LOGIN_WALL`:** The site wanted a login. Ask the user whether to use their browser's cookies for that site (`--cookies-from-browser chrome`, or `edge`/`firefox`). They are read locally by yt-dlp and never shared. Never use cookies without asking. Private reels can't be fetched at all; say so.

## 2. Read everything
1. Read `report.md`.
2. Read **every** `timeline_*.jpg` sheet (0.5 s steps for the first 3 s, then 1 s) and every `shots_*.jpg` sheet (one frame per shot, labelled with its cut time). Don't analyse from the report alone: the images are the video.
3. Treat the transcript carefully. Whisper transcribes song lyrics as garbled sentences. If the text doesn't fit the visuals or reads like lyrics, call the audio "music (with vocals)" and don't quote it as narration.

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
- **Audio:** voiceover or music only, loudness, and the transcript when it is real speech.
- **Text:** the on-screen text, the caption's structure, the hashtags and the call to action.
- **Numbers:** likes, comments and views from the report, when present.
- **What to borrow:** 3-5 concrete, transferable moves. If the user has their own video kit or skill (Manim, Remotion, a template), map each move onto it, for example "rescale the axes while the curve grows, in scene 5".

Be concrete and check claims against the frames. If something can't be seen in the frames (fine easing, exact transitions), say it is inferred.

## 4. Rules
- Study, don't copy. Don't re-upload or republish the downloaded video, its audio or its frames; they belong to the creator. Borrow techniques, not assets, characters or exact designs.
- One link at a time. Don't bulk-download a creator's feed (Instagram's terms discourage automated access).
- The downloads live in the system temp folder. Offer to delete `<system temp>/reel-watch/<id>/` when the user is done.
- When several links are pasted, run them one after another, then compare them in one table (hook, length, cuts per second, style, audio, engagement).
