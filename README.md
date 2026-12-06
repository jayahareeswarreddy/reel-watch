# reel-watch

**Paste a reel link into Claude Code, Codex or Cursor and the agent watches it.**

Coding agents can read images but not video. `reel-watch` is an agent skill plus one Python script. Given an Instagram reel, a TikTok, a YouTube Short, an X video or a local file, it:

1. downloads the video locally with [yt-dlp](https://github.com/yt-dlp/yt-dlp);
2. finds every cut with ffmpeg scene detection;
3. makes labelled **frame sheets**: one frame per shot, plus a timeline (every 0.5 s in the 3-second hook, then every second);
4. transcribes the voice **on your machine** with [faster-whisper](https://github.com/SYSTRAN/faster-whisper), with word timings;
5. measures loudness and pulls the post's caption, likes, comments and views;
6. writes it all to `report.md`.

The skill then tells the agent to read every sheet and write a breakdown: the hook (0-2 s), beat by beat with timestamps, the edit and motion, the look, the audio, the text, the numbers, and 3-5 moves worth borrowing for your own videos.

[![ci](https://github.com/jayahareeswarreddy/reel-watch/actions/workflows/ci.yml/badge.svg)](https://github.com/jayahareeswarreddy/reel-watch/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.9%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

## Install

You need Python 3.9+ and [ffmpeg](https://ffmpeg.org/download.html) (with ffprobe) on your PATH.

```bash
pip install -r requirements.txt     # yt-dlp, Pillow, numpy, faster-whisper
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

**Manual:** copy `skills/reel-watch/` into `~/.claude/skills/`, `~/.agents/skills/` or your agent's skills folder.

## Use

Just paste a link:

```
watch this https://www.instagram.com/reel/XXXXXXXXXXX/
```

Or run the script yourself:

```bash
python skills/reel-watch/scripts/watch.py <link-or-file> [options]
```

| Option | Use |
|---|---|
| `--out DIR` | Where to write the output. Default: `<system temp>/reel-watch/<video id>/` (`%TEMP%`, `$TMPDIR` or `/tmp`) |
| `--model tiny\|base\|small\|medium\|large-v3\|turbo` | Whisper model. Default `base`; falls back to a smaller one if it fails (RAM, no network) |
| `--item N` | Which video of an Instagram carousel post |
| `--scene 0.2` | More sensitive cut detection (default 0.30) |
| `--no-transcript` | Skip transcription (music-only reels) |
| `--cookies-from-browser chrome` | Use your browser's login if Instagram asks for one (see Privacy) |

Output folder:

```
report.md          post stats, caption, cuts, loudness, transcript, list of images
shots_1.jpg        one frame per shot, labelled with its cut time
timeline_1.jpg     the timeline sheet
transcript.json    segments with word timings
reel.mp4           the downloaded video
```

## Privacy and fair use

- **Everything runs locally.** The link goes only to the site it points at, through yt-dlp. No third-party API sees it.
- **Cookies are opt-in.** Public reels usually download without a login. If Instagram shows a login wall, the script prints `LOGIN_WALL` and the skill tells the agent to **ask you first** before reading your browser's cookies. Private reels can't be fetched.
- **Study, don't copy.** The skill tells the agent not to re-upload the video, its audio or its frames, and to borrow techniques, not assets. It fetches one link at a time and never scrapes a whole feed.
- Downloads go to the temp folder; the agent offers to delete them when you're done.

## Tests

```bash
python -m unittest discover -s tests -v
```

The tests build small videos with ffmpeg (3 hard cuts, with and without sound) and run the whole pipeline on them offline, with yt-dlp replaced by a fake. They cover link IDs, carousels, the login-wall check, model fallback, bad frames and unreadable files. They need no network and no whisper model. CI runs them on Linux, macOS and Windows, on Python 3.9 and 3.12.

## License

MIT
