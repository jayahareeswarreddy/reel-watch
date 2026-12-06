"""Turn a reel link (Instagram, TikTok, YouTube Shorts, ...) or a local video into things Claude can read:
labelled frame sheets, a cut list, a timed transcript and the post's metadata, all summed up in report.md.

usage: python watch.py <url-or-file> [--out DIR] [--model small] [--cookies-from-browser chrome]
Everything stays on this machine: yt-dlp downloads, ffmpeg cuts frames, faster-whisper transcribes locally.
"""
import argparse, json, pathlib, re, subprocess, sys, tempfile

from PIL import Image, ImageDraw, ImageFont

TILE_W = 270
COLS = 6
MAX_TILES = 36            # per sheet


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


# ---------------------------------------------------------------- download
def download(url, out, cookies_browser=None):
    import yt_dlp
    opts = {"outtmpl": str(out / "reel.%(ext)s"), "format": "bv*+ba/b", "merge_output_format": "mp4",
            "noplaylist": True, "writeinfojson": True, "quiet": True, "no_warnings": True}
    if cookies_browser:
        opts["cookiesfrombrowser"] = (cookies_browser,)
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
    except Exception as e:  # yt_dlp.utils.DownloadError and friends
        msg = str(e)
        if re.search(r"login|log in|rate-limit|not available|cookies", msg, re.I):
            raise SystemExit(
                "LOGIN_WALL: Instagram refused the download without a login.\n"
                "Ask the user before retrying with --cookies-from-browser <chrome|edge|firefox> (it reads their "
                "browser's Instagram cookies locally; nothing is sent anywhere else).\n" + msg)
        raise SystemExit("DOWNLOAD_FAILED: " + msg)
    vid = next(out.glob("reel.mp4"), None) or next(iter(sorted(out.glob("reel.*"))), None)
    return vid, info


def meta_from(info):
    keep = ["title", "uploader", "uploader_id", "channel", "upload_date", "duration", "view_count", "like_count",
            "comment_count", "width", "height", "fps", "webpage_url", "description", "track", "artist"]
    return {k: info.get(k) for k in keep if info.get(k) not in (None, "")}


# ---------------------------------------------------------------- video facts
def duration(video):
    return float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)]).stdout)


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
    sh(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", str(video), "-frames:v", "1",
        "-vf", f"scale={TILE_W}:-2", str(path)])
    return Image.open(path).convert("RGB") if path.exists() else None


def label(im, text):
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("arial.ttf", 18)
    except OSError:
        f = ImageFont.load_default()
    w = d.textlength(text, font=f)
    d.rectangle([0, 0, w + 12, 26], fill=(0, 0, 0))
    d.text((6, 3), text, fill=(255, 210, 80), font=f)
    return im


def sheets(video, shots, out, stem):
    """shots: [(t, label)] -> one or more contact sheets"""
    tmp = out / "frames"
    tmp.mkdir(exist_ok=True)
    tiles = []
    for i, (t, lab) in enumerate(shots):
        im = frame(video, t, tmp / f"{stem}_{i:03d}.png")
        if im is not None:
            tiles.append(label(im, lab))
    paths = []
    for s in range(0, len(tiles), MAX_TILES):
        part = tiles[s:s + MAX_TILES]
        w, h = part[0].size
        cols = min(COLS, len(part))
        rows = (len(part) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * w + (cols + 1) * 6, rows * h + (rows + 1) * 6), (40, 44, 52))
        for i, im in enumerate(part):
            r, c = divmod(i, cols)
            sheet.paste(im, (6 + c * (w + 6), 6 + r * (h + 6)))
        p = out / f"{stem}_{s // MAX_TILES + 1}.jpg"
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


def transcribe(video, model_name):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None, "faster-whisper is not installed (pip install faster-whisper)"
    # smaller models need less RAM: fall back when memory is short (e.g. while another render runs)
    names = [model_name] + [m for m in ("base", "tiny") if m != model_name and
                            ["tiny", "base", "small", "medium"].index(m) < ["tiny", "base", "small", "medium"].index(model_name)]
    for k, name in enumerate(names):
        try:
            model = WhisperModel(name, device="cpu", compute_type="int8")
            segs, info = model.transcribe(audio_array(video), vad_filter=True, word_timestamps=True)
            segs = list(segs)
            break
        except (RuntimeError, MemoryError) as e:
            if k == len(names) - 1:
                return None, f"transcription failed: {e}"
            print(f"whisper '{name}' failed ({str(e)[:60]}), trying '{names[k + 1]}'", flush=True)
    rows = [{"start": s.start, "end": s.end, "text": s.text.strip(),
             "words": [{"w": w.word.strip(), "t": round(w.start, 2)} for w in (s.words or [])]} for s in segs]
    return rows, f"{info.language} (p={info.language_probability:.2f}, model {name})"


def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("--out")
    ap.add_argument("--model", default="base", help="whisper model: tiny, base, small, medium (more RAM)")
    ap.add_argument("--cookies-from-browser", dest="cookies")
    ap.add_argument("--scene", type=float, default=0.30, help="cut sensitivity (lower = more cuts)")
    ap.add_argument("--no-transcript", action="store_true")
    a = ap.parse_args()

    src = a.src
    is_file = pathlib.Path(src).exists()
    sid = pathlib.Path(src).stem if is_file else (re.findall(r"/(?:reel|reels|p|tv|video|shorts)/([\w-]+)", src) or ["reel"])[0]
    out = pathlib.Path(a.out) if a.out else pathlib.Path(tempfile.gettempdir()) / "reel-watch" / sid
    out.mkdir(parents=True, exist_ok=True)

    if is_file:
        video, meta = pathlib.Path(src), {}
    else:
        video, info = download(src, out, a.cookies)
        meta = meta_from(info)
    if not video or not video.exists():
        raise SystemExit("DOWNLOAD_FAILED: no video file was written")

    D = duration(video)
    cut_ts = cuts(video, a.scene)
    shots_len = [b - a_ for a_, b in zip([0.0] + cut_ts, cut_ts + [D])]

    # sheet 1: every shot (first frame just after each cut, + the opening frame)
    cut_shots = [(0.05, "0:00.0 start")] + [(t + 0.08, f"{mmss(t)} cut") for t in cut_ts]
    # sheet 2: timeline, dense in the hook (every 0.5 s for 3 s), then every 1 s (every 2 s past 60 s)
    tl, t = [], 0.0
    while t < D - 0.05:
        tl.append((t, mmss(t)))
        t += 0.5 if t < 3 else (1.0 if t < 60 else 2.0)
    s_cuts = sheets(video, cut_shots, out, "shots")
    s_time = sheets(video, tl, out, "timeline")

    rows, lang = (None, "skipped") if a.no_transcript else transcribe(video, a.model)
    lufs = loudness(video)

    # ---- report
    L = [f"# Reel: {meta.get('title') or sid}", ""]
    if meta:
        L += ["## Post", "| field | value |", "|---|---|"]
        for k, v in meta.items():
            if k != "description":
                L.append(f"| {k} | {v} |")
        if meta.get("description"):
            L += ["", "**Caption:**", "", "> " + meta["description"].replace("\n", "\n> ")]
        L.append("")
    L += ["## Edit", f"- duration: {D:.1f} s; {len(cut_ts)} cuts -> {len(cut_ts) + 1} shots; "
          f"{(len(cut_ts)) / D:.2f} cuts/s; median shot {sorted(shots_len)[len(shots_len) // 2]:.1f} s",
          f"- integrated loudness: {lufs} LUFS" if lufs is not None else "- no audio track",
          "- cut times: " + (", ".join(mmss(t) for t in cut_ts) if cut_ts else "none (one continuous shot)"), ""]
    L += ["## Transcript", f"language: {lang}", ""]
    if rows:
        L += [f"- [{mmss(r['start'])}-{mmss(r['end'])}] {r['text']}" for r in rows]
    elif rows is not None:
        L.append("(no speech detected: music / sound only)")
    L += ["", "## Look at these (Read each image)"]
    L += [f"- shots (one frame per shot, labelled with its cut time): `{p}`" for p in s_cuts]
    L += [f"- timeline (0.5 s steps in the first 3 s, then 1 s): `{p}`" for p in s_time]
    L += [f"- video: `{video}`"]
    rep = out / "report.md"
    rep.write_text("\n".join(L) + "\n", encoding="utf-8")
    if rows is not None:
        (out / "transcript.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print(rep)


if __name__ == "__main__":
    main()
