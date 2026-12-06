# reel-watch

**Paste a reel link into Claude Code, Codex or Cursor and the agent watches it.**

Coding agents can read images but not video. `reel-watch` is an agent skill plus one Python script. Given an Instagram reel, a TikTok, a YouTube Short, an X video or a local file, it:

1. downloads the video locally with [yt-dlp](https://github.com/yt-dlp/yt-dlp), or reads your file, and lists its resolution, fps, codecs and bitrate;
2. finds every cut with ffmpeg scene detection;
3. makes labelled **frame sheets** in one ffmpeg pass: a **hook close-up** (every 0.25 s of the first 2 s), one frame per shot, and a timeline;
4. uses the site's **own captions** when there are any (YouTube), or else transcribes the voice **on your machine** with [faster-whisper](https://github.com/SYSTRAN/faster-whisper), with word timings, then works out the **speech pacing** (first word, words per minute, pauses);
5. reads the **on-screen text** every second with [RapidOCR](https://github.com/RapidAI/RapidOCR);
6. measures loudness, draws a **loudness-over-time graph**, finds the **tempo and beats**, and counts how many cuts land on the beat;
7. pulls the post's caption, music, likes, comments and views;
8. writes it all to `report.md` and `report.json`, and, given several links, a **comparison table**;
9. **remembers** what it has watched: the same link or file again returns the earlier report at once (`--fresh` redoes it).

The skill then tells the agent to read every sheet and write a breakdown: the hook (0-2 s), beat by beat with timestamps, the edit and motion, the look, the audio, the text, the numbers, 3-5 moves worth borrowing, and **my remake**: a one-line plan to redo it in your own niche and voice.

[![ci](https://github.com/jayahareeswarreddy/reel-watch/actions/workflows/ci.yml/badge.svg)](https://github.com/jayahareeswarreddy/reel-watch/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.9%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

## Install

You need Python 3.9+ and [ffmpeg](https://ffmpeg.org/download.html) (with ffprobe) on your PATH.

```bash
pip install -r requirements.txt     # yt-dlp, Pillow, numpy, faster-whisper, rapidocr, onnxruntime
```

**Any agent** (via [skills.sh](https://skills.sh)):

```bash
npx skills add jayahareeswarreddy/reel-watch
```

**Claude Code** (plugin):

```bash
claude plugin marketplace add jayahareeswarreddy/reel-watch
claude plugin install reel-watch@reel-watch
```

**Claude Code, Codex, OpenClaw** (installer):

```bash
git clone https://github.com/jayahareeswarreddy/reel-watch
cd reel-watch
./install.sh            # macOS / Linux / Git Bash
.\install.ps1           # Windows PowerShell
```

The installers also check for ffmpeg and the Python packages, and offer to `pip install` what's missing (`--deps` / `-Deps` installs without asking).

**Manual:** copy `skills/reel-watch/` into `~/.claude/skills/`, `~/.agents/skills/` or your agent's skills folder.

## Use

Just paste a link:

```
watch this https://www.instagram.com/reel/XXXXXXXXXXX/
```

Or run the script yourself:

```bash
python skills/reel-watch/scripts/watch.py <link-or-file> [options]
python skills/reel-watch/scripts/watch.py <link1> <link2> <link3>     # each one, then compare_<id>.md
```

| Option | Use |
|---|---|
| `--out DIR` | Where to write the output. Default: `<system temp>/reel-watch/<video id>/` (`%TEMP%`, `$TMPDIR` or `/tmp`) |
| `--model tiny\|base\|small\|medium\|large-v3\|turbo` | Whisper model. Default `base`; falls back to a smaller one if it fails (RAM, no network) |
| `--item N` | Which video of an Instagram carousel post |
| `--scene 0.2` | More sensitive cut detection (default 0.30) |
| `--no-transcript` | Skip transcription (music-only reels) |
| `--no-ocr` | Skip reading on-screen text (faster) |
| `--whisper` | Use Whisper even when the site has captions |
| `--fresh` | Analyse again instead of reusing an earlier report |
| `--clean` | After the report, delete the downloaded video and raw frames |
| `--compare DIR ...` | Compare earlier runs (report folders or `report.json` files) without downloading again |
| `--cookies-from-browser chrome` | Use your browser's login if Instagram asks for one (see Privacy) |

Output folder:

```
report.md          post stats, video facts, cuts, audio, transcript, pacing, on-screen text, list of images
report.json        the same data for scripts
hook_1.jpg         every 0.25 s of the first 2 s
shots_1.jpg        one frame per shot, labelled with its cut time
timeline_1.jpg     the timeline sheet
loudness.png       loudness over time, cuts in red, beats as ticks
transcript.json    segments with word timings
reel.mp4           the downloaded video (removed by --clean)
```

## Privacy and fair use

- **Everything runs locally.** The link goes only to the site it points at, through yt-dlp. No third-party API sees it. The Whisper and OCR model files are downloaded once, on first use.
- **Cookies are opt-in.** Public reels usually download without a login. If Instagram shows a login wall, the script prints `LOGIN_WALL` and the skill tells the agent to **ask you first** before reading your browser's cookies. Private reels can't be fetched.
- **Study, don't copy.** The skill tells the agent not to re-upload the video, its audio or its frames, and to borrow techniques, not assets. It fetches one link at a time and never scrapes a whole feed.
- Downloads go to the temp folder; the agent offers to delete them when you're done.

## Tests

```bash
python -m unittest discover -s tests -v
```

The tests build small videos with ffmpeg (3 hard cuts, with and without sound) and run the whole pipeline on them offline, with yt-dlp replaced by a fake. They cover link IDs, carousels, the login-wall check, model fallback, bad frames, unreadable files, the one-pass frame grab, video facts, speech pacing, beat detection on a click track, OCR on burned-in text, `--compare` and `--clean`. They need no network and no whisper model. CI runs them on Linux, macOS and Windows, on Python 3.9 and 3.12.

## License

MIT
