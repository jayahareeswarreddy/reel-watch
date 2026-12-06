"""Turn a reel link (Instagram, TikTok, YouTube Shorts, ...) or a local video into things Claude can read:
labelled frame sheets, a cut list, a timed transcript and the post's metadata, all summed up in report.md.

usage: python watch.py <url-or-file> [--out DIR] [--model base] [--item N] [--cookies-from-browser chrome]
Everything stays on this machine: yt-dlp downloads, ffmpeg cuts frames, faster-whisper transcribes locally.

Lines starting with these markers tell the agent what went wrong:
  MISSING          a dependency is not installed
  LOGIN_WALL       the site wants a login (ask the user before using browser cookies)
  DOWNLOAD_FAILED  the download failed for another reason (geo block, removed post, network)
  BAD_VIDEO        the file has no readable duration
"""
import argparse, copy, functools, hashlib, json, pathlib, re, shutil, subprocess, sys, tempfile

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    raise SystemExit("MISSING: Pillow is not installed. Run: pip install yt-dlp Pillow numpy faster-whisper")

TILE_W = 240
COLS = 6
MAX_SIDE = 1568           # Claude scales images down past ~1568 px on the long side; stay under it
MAX_ROWS = 4
VIDEO_EXT = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
LADDER = ["tiny", "base", "small", "medium"]
PIP_HINT = "pip install yt-dlp Pillow numpy faster-whisper"


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def safe_id(s):
    return re.sub(r"[^\w-]+", "_", str(s)).strip("_")[:80] or "reel"


def url_id(url):
    return "url_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------- download
def classify_error(url, msg):
    """LOGIN_WALL only for real login/bot walls; geo blocks and removed posts are DOWNLOAD_FAILED"""
    if re.search(r"country|location|geo.?restrict|removed|deleted|private video", msg, re.I):
        return "DOWNLOAD_FAILED"
    pat = r"login|log in|sign in|cookies|not a bot"
    if "instagram.com" in url:      # Instagram's login wall says "not available, rate-limit reached or login required"
        pat += r"|rate-limit|not available"
    return "LOGIN_WALL" if re.search(pat, msg, re.I) else "DOWNLOAD_FAILED"


def pick_video(out):
    """fallback when yt-dlp doesn't report the file: a real video, never reel.info.json or reel.f137.mp4 parts"""
    vids = [p for p in out.glob("reel.*") if p.suffix.lower() in VIDEO_EXT and not re.search(r"\.f\d+\.", p.name)]
    vids.sort(key=lambda p: (p.suffix.lower() != ".mp4", p.name))
    return vids[0] if vids else None


def video_entries(info):
    """a single video -> [info]; a playlist / Instagram carousel -> its video entries"""
    if info.get("_type") != "playlist" and "entries" not in info:
        return [info]
    return [e for e in (info.get("entries") or []) if e and e.get("vcodec", "x") != "none"]


def fetch(url, out_arg, cookies_browser=None, item=1):
    """returns (video path, meta, out dir, note)"""
    try:
        import yt_dlp
    except ImportError:
        raise SystemExit("MISSING: yt-dlp is not installed. Run: " + PIP_HINT)
    common = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True}
    if cookies_browser:
        common["cookiesfrombrowser"] = (cookies_browser,)
    try:
        with yt_dlp.YoutubeDL(common) as y:
            info = y.extract_info(url, download=False)
        entries = video_entries(info)
        if not entries:
            raise SystemExit("DOWNLOAD_FAILED: the post has no video (an image-only post?)")
        k = min(max(item, 1), len(entries))
        entry = copy.deepcopy(entries[k - 1])
        note = f"carousel with {len(entries)} videos: this is video {k} (use --item N for another)" if len(entries) > 1 else ""
        vid_id = safe_id(entry.get("id") or info.get("id") or url_id(url))
        out = pathlib.Path(out_arg) if out_arg else pathlib.Path(tempfile.gettempdir()) / "reel-watch" / vid_id
        out.mkdir(parents=True, exist_ok=True)
        opts = dict(common, outtmpl=str(out / "reel.%(ext)s"), format="bv*+ba/b", merge_output_format="mp4",
                    writeinfojson=True)
        with yt_dlp.YoutubeDL(opts) as y:
            done = y.process_ie_result(entry, download=True)
    except SystemExit:
        raise
    except Exception as e:  # yt_dlp.utils.DownloadError and friends
        msg = str(e)
        kind = classify_error(url, msg)
        if kind == "LOGIN_WALL":
            raise SystemExit(
                "LOGIN_WALL: the site refused the download without a login.\n"
                "Ask the user before retrying with --cookies-from-browser <chrome|edge|firefox> (it reads their "
                "browser's cookies locally; nothing is sent anywhere else).\n" + msg)
        raise SystemExit("DOWNLOAD_FAILED: " + msg)
    video = None
    for d in (done or {}).get("requested_downloads") or []:
        p = pathlib.Path(d.get("filepath") or d.get("filename") or "")
        if p.is_file():
            video = p
    video = video or pick_video(out)
    meta = meta_from(info, entry)
    return video, meta, out, note


def meta_from(top, entry=None):
    """entry fields win; the playlist (carousel) fills in what the entry lacks"""
    keep = ["title", "uploader", "uploader_id", "channel", "upload_date", "duration", "view_count", "like_count",
            "comment_count", "width", "height", "fps", "webpage_url", "description", "track", "artist"]
    meta = {}
    for src in (top, entry or {}):
        for k in keep:
            if src.get(k) not in (None, ""):
                meta[k] = src[k]
    d = str(meta.get("upload_date", ""))
    if re.fullmatch(r"\d{8}", d):
        meta["upload_date"] = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return meta


# ---------------------------------------------------------------- video facts
def probe(video):
    """(duration or None, has_audio)"""
    r = sh(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,duration",
            "-of", "json", str(video)])
    try:
        j = json.loads(r.stdout or "{}")
    except ValueError:
        j = {}
    streams = j.get("streams") or []
    dur = None
    for v in [(j.get("format") or {}).get("duration")] + [s.get("duration") for s in streams]:
        try:
            dur = float(v)
        except (TypeError, ValueError):
            continue
        if dur > 0:
            break
        dur = None
    return dur, any(s.get("codec_type") == "audio" for s in streams)


def cuts(video, thresh):
    """times where the picture changes a lot (hard cuts and big transitions)"""
    r = sh(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-an", "-vf",
            f"select='gt(scene,{thresh})',showinfo", "-f", "null", "-"])
    ts = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", r.stderr)]
    out = []
    for t in ts:                       # merge detections closer than 0.25 s (one transition)
        if not out or t - out[-1] > 0.25:
            out.append(t)
    return out


def loudness(video):
    r = sh(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-map", "0:a:0?", "-af", "ebur128", "-f", "null", "-"])
    m = re.findall(r"I:\s+(-?[0-9.]+) LUFS", r.stderr)
    return float(m[-1]) if m else None


# ---------------------------------------------------------------- frame sheets
def frame(video, t, path):
    """one frame, or None if ffmpeg couldn't write a readable one (never a stale file from an earlier run)"""
    if path.exists():
        path.unlink()
    r = sh(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", str(video), "-frames:v", "1",
            "-vf", f"scale={TILE_W}:-2", str(path)])
    if r.returncode != 0 or not path.exists() or path.stat().st_size == 0:
        return None
    try:
        with Image.open(path) as im:
            return im.convert("RGB")
    except OSError:                    # includes PIL.UnidentifiedImageError
        return None


@functools.lru_cache(maxsize=None)
def font(size=18):
    for name in ("arial.ttf", "Arial.ttf", "DejaVuSans.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=size)     # Pillow >= 10.1
    except TypeError:
        return ImageFont.load_default()


def label(im, text):
    d = ImageDraw.Draw(im)
    f = font(18)
    w = d.textlength(text, font=f)
    d.rectangle([0, 0, w + 12, 26], fill=(0, 0, 0))
    d.text((6, 3), text, fill=(255, 210, 80), font=f)
    return im


def per_sheet(tile_h):
    """tiles per sheet so both sides stay under MAX_SIDE"""
    rows = max(1, min(MAX_ROWS, (MAX_SIDE - 6) // (tile_h + 6)))
    return COLS * rows


def sheets(video, shots, out, stem):
    """shots: [(t, label)] -> one or more contact sheets"""
    tmp = out / "frames"
    tmp.mkdir(exist_ok=True)
    tiles = []
    for i, (t, lab) in enumerate(shots):
        im = frame(video, t, tmp / f"{stem}_{i:03d}.png")
        if im is not None:
            tiles.append(label(im, lab))
    if not tiles:
        return []
    n = per_sheet(tiles[0].size[1])
    paths = []
    for s in range(0, len(tiles), n):
        part = tiles[s:s + n]
        w, h = part[0].size
        cols = min(COLS, len(part))
        rows = (len(part) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * w + (cols + 1) * 6, rows * h + (rows + 1) * 6), (40, 44, 52))
        for i, im in enumerate(part):
            r, c = divmod(i, cols)
            sheet.paste(im, (6 + c * (w + 6), 6 + r * (h + 6)))
        p = out / f"{stem}_{s // n + 1}.jpg"
        sheet.save(p, quality=88)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- transcript
def audio_array(video):
    """16 kHz mono float32 via ffmpeg (faster-whisper's own decoder needs a matching PyAV version)"""
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32)


def model_ladder(name):
    """the asked model, then smaller ones (less RAM). Unknown names (large-v3, turbo, ...) fall back to small/base/tiny."""
    smaller = [m for m in ("small", "base", "tiny")
               if m != name and (name not in LADDER or LADDER.index(m) < LADDER.index(name))]
    return [name] + smaller


def transcribe(video, model_name):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None, "faster-whisper is not installed (pip install faster-whisper)"
    audio = audio_array(video)
    if audio.size == 0:
        return None, "no audio decoded"
    names = model_ladder(model_name)
    for k, name in enumerate(names):
        try:
            model = WhisperModel(name, device="cpu", compute_type="int8")
            segs, info = model.transcribe(audio, vad_filter=True, word_timestamps=True)
            segs = list(segs)
            break
        except Exception as e:  # out of memory, no network for the model download, unknown model name
            if k == len(names) - 1:
                return None, f"transcription failed: {str(e)[:200]}"
            print(f"whisper '{name}' failed ({str(e)[:60]}), trying '{names[k + 1]}'", flush=True)
    rows = [{"start": s.start, "end": s.end, "text": s.text.strip(),
             "words": [{"w": w.word.strip(), "t": round(w.start, 2)} for w in (s.words or [])]} for s in segs]
    return rows, f"{info.language} (p={info.language_probability:.2f}, model {name})"


def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def cell(v):
    """safe inside a markdown table cell"""
    return re.sub(r"\s*[\r\n]+\s*", " ", str(v)).replace("|", "\\|")


def clean(out):
    """drop output from an earlier run in the same folder (the downloaded video stays)"""
    shutil.rmtree(out / "frames", ignore_errors=True)
    for pat in ("shots_*.jpg", "timeline_*.jpg", "report.md", "transcript.json"):
        for p in out.glob(pat):
            p.unlink()


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out", help="output folder (default: <system temp>/reel-watch/<id>)")
    ap.add_argument("--model", default="base", help="whisper model: tiny, base, small, medium, large-v3, turbo ...")
    ap.add_argument("--item", type=int, default=1, help="which video of a carousel post (1-based)")
    ap.add_argument("--cookies-from-browser", dest="cookies")
    ap.add_argument("--scene", type=float, default=0.30, help="cut sensitivity (lower = more cuts)")
    ap.add_argument("--no-transcript", action="store_true")
    a = ap.parse_args()

    missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
    if missing:
        raise SystemExit(f"MISSING: {' and '.join(missing)} not found on PATH. Install ffmpeg (https://ffmpeg.org/download.html).")

    src, note = a.src, ""
    if pathlib.Path(src).is_file():
        p = pathlib.Path(src).resolve()
        video, meta = p, {}
        sid = safe_id(p.stem) + "_" + hashlib.sha1(str(p).encode("utf-8")).hexdigest()[:6]
        out = pathlib.Path(a.out) if a.out else pathlib.Path(tempfile.gettempdir()) / "reel-watch" / sid
        out.mkdir(parents=True, exist_ok=True)
    else:
        video, meta, out, note = fetch(src, a.out, a.cookies, a.item)
        sid = out.name
    if not video or not video.exists():
        raise SystemExit("DOWNLOAD_FAILED: no video file was written")
    clean(out)

    D, has_audio = probe(video)
    if not D and meta.get("duration"):
        D = float(meta["duration"])
    if not D or D <= 0:
        raise SystemExit(f"BAD_VIDEO: could not read a duration from {video}")
    cut_ts = cuts(video, a.scene)
    shots_len = [b - a_ for a_, b in zip([0.0] + cut_ts, cut_ts + [D])]

    # sheet 1: every shot (first frame just after each cut, + the opening frame); never seek past the end
    last = max(D - 0.1, 0)
    cut_shots = [(0.05, "0:00.0 start")] + [(min(t + 0.08, last), f"{mmss(t)} cut") for t in cut_ts]
    # sheet 2: timeline, dense in the hook (every 0.5 s for 3 s), then every 1 s (every 2 s past 60 s)
    tl, t = [], 0.0
    while t < D - 0.05:
        tl.append((t, mmss(t)))
        t += 0.5 if t < 3 else (1.0 if t < 60 else 2.0)
    s_cuts = sheets(video, cut_shots, out, "shots")
    s_time = sheets(video, tl, out, "timeline")

    if a.no_transcript:
        rows, lang = None, "skipped"
    elif not has_audio:
        rows, lang = None, "no audio track"
    else:
        rows, lang = transcribe(video, a.model)
    lufs = loudness(video) if has_audio else None

    # ---- report
    L = [f"# Reel: {cell(meta.get('title') or sid)}", ""]
    if note:
        L += [f"> {note}", ""]
    if meta:
        L += ["## Post", "| field | value |", "|---|---|"]
        for k, v in meta.items():
            if k != "description":
                L.append(f"| {k} | {cell(v)} |")
        if meta.get("description"):
            L += ["", "**Caption:**", "", "> " + meta["description"].replace("\n", "\n> ")]
        L.append("")
    L += ["## Edit", f"- duration: {D:.1f} s; {len(cut_ts)} cuts -> {len(cut_ts) + 1} shots; "
          f"{len(cut_ts) / D:.2f} cuts/s; median shot {sorted(shots_len)[len(shots_len) // 2]:.1f} s",
          f"- integrated loudness: {lufs} LUFS" if lufs is not None else "- no audio track" if not has_audio
          else "- loudness: not measured",
          "- cut times: " + (", ".join(mmss(t) for t in cut_ts) if cut_ts else "none (one continuous shot)"), ""]
    L += ["## Transcript", f"language: {lang}", ""]
    if rows:
        L += [f"- [{mmss(r['start'])}-{mmss(r['end'])}] {r['text']}" for r in rows]
    elif rows is not None:
        L.append("(no speech detected: music / sound only)")
    L += ["", "## Look at these (Read each image)"]
    L += [f"- shots (one frame per shot, labelled with its cut time): `{p}`" for p in s_cuts]
    L += [f"- timeline (0.5 s steps in the first 3 s, then 1 s): `{p}`" for p in s_time]
    if not s_cuts and not s_time:
        L.append("- (no frames could be extracted)")
    L += [f"- video: `{video}`"]
    rep = out / "report.md"
    rep.write_text("\n".join(L) + "\n", encoding="utf-8")
    if rows is not None:
        (out / "transcript.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(rep)


if __name__ == "__main__":
    main()
