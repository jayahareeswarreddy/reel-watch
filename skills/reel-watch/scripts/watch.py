"""Turn a reel link (Instagram, TikTok, YouTube Shorts, ...) or a local video into things Claude can read:
labelled frame sheets, a cut list, a timed transcript, on-screen text, speech pacing, loudness and beats,
and the post's metadata, all summed up in report.md (and report.json).

usage: python watch.py <url-or-file> [more links...] [--out DIR] [--model base] [--item N] [--clean]
       python watch.py --compare <report folder or report.json> <another> ...
Everything stays on this machine: yt-dlp downloads, ffmpeg cuts frames, faster-whisper transcribes and
rapidocr reads on-screen text locally (the two model files are fetched once on first use).

Lines starting with these markers tell the agent what went wrong:
  MISSING          a dependency is not installed
  LOGIN_WALL       the site wants a login (ask the user before using browser cookies)
  DOWNLOAD_FAILED  the download failed for another reason (geo block, removed post, network)
  BAD_VIDEO        the file has no readable duration
"""
import argparse, copy, datetime, difflib, fractions, functools, hashlib, json, os, pathlib, re, shutil, subprocess, sys, tempfile
import urllib.parse

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    raise SystemExit("MISSING: Pillow is not installed. Run: pip install yt-dlp Pillow numpy faster-whisper rapidocr onnxruntime")

TILE_W = 240
COLS = 6
HOOK_W, HOOK_COLS = 360, 4   # hook close-up: bigger tiles
OCR_W = 720
MAX_SIDE = 1568              # Claude scales images down past ~1568 px on the long side; stay under it
MAX_ROWS = 4
BATCH = 150                  # frames per ffmpeg pass
NUMBER = re.compile(r"^[-+−]?\d+([.,]\d+)?%?$")   # bare numbers are axis ticks, not captions
STEADY = 3.0                 # beat strength needed to report a tempo
ON_BEAT = 0.07               # a cut within 70 ms of a beat counts as on the beat
VIDEO_EXT = {".mp4", ".webm", ".mkv", ".mov", ".m4v"}
LADDER = ["tiny", "base", "small", "medium"]
PIP_HINT = "pip install yt-dlp Pillow numpy faster-whisper rapidocr onnxruntime"


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def safe_id(s):
    return re.sub(r"[^\w-]+", "_", str(s)).strip("_")[:80] or "reel"


def url_id(url):
    return "url_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]


def default_base():
    return pathlib.Path(tempfile.gettempdir()) / "reel-watch"


# ---------------------------------------------------------------- download
def classify_error(url, msg):
    """LOGIN_WALL only for real login/bot walls; geo blocks and removed posts are DOWNLOAD_FAILED"""
    if re.search(r"country|location|geo.?restrict|removed|deleted|private video", msg, re.I):
        return "DOWNLOAD_FAILED"
    pat = r"login|log in|sign in|cookies|not a bot"
    if "instagram.com" in url:      # Instagram's login wall says "not available, rate-limit reached or login required"
        pat += r"|rate-limit|not available"
    return "LOGIN_WALL" if re.search(pat, msg, re.I) else "DOWNLOAD_FAILED"


def yt_dlp_version():
    try:
        from yt_dlp.version import __version__
        return __version__
    except ImportError:
        return "unknown"


def ytdlp_status(version):
    """'yt-dlp 2026.12.12 (3 days old)': Instagram breaks old yt-dlp versions often, so a login wall
    from an old copy may only need an update"""
    try:
        age = (datetime.date.today() - datetime.date(*map(int, version.split(".")[:3]))).days
    except (ValueError, TypeError):
        return f"yt-dlp {version}"
    return f"yt-dlp {version} ({age} day{'' if age == 1 else 's'} old)"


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


def pick_captions(entry):
    """(language key, auto-generated?) of the best captions the site offers, or (None, False).
    Captions made by the creator win over auto-generated ones; the video's own language over English."""
    lang = (entry.get("language") or "").split("-")[0]
    prefs = ([lang + "-orig", lang] if lang else []) + ["en-orig", "en", "en-US", "en-GB"]
    for kind in ("subtitles", "automatic_captions"):
        subs = {k: v for k, v in (entry.get(kind) or {}).items() if k != "live_chat" and v}
        for p in prefs:
            if p in subs:
                return p, kind == "automatic_captions"
        if kind == "subtitles" and len(subs) == 1:     # a single creator track in another language
            return next(iter(subs)), False
    return None, False


def fetch(url, out_arg, cookies_browser=None, item=1, base=None, captions=True):
    """returns (video path, meta, out dir, note, captions) where captions is {path, lang, auto} or None"""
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
        out = pathlib.Path(out_arg) if out_arg else (base or default_base()) / vid_id
        out.mkdir(parents=True, exist_ok=True)
        opts = dict(common, outtmpl=str(out / "reel.%(ext)s"), format="bv*+ba/b", merge_output_format="mp4",
                    writeinfojson=True)
        cap_lang, cap_auto = pick_captions(entry) if captions else (None, False)
        if cap_lang:                   # the site's own captions come down with the video: no Whisper needed
            opts.update(subtitleslangs=[cap_lang], subtitlesformat="vtt",
                        writesubtitles=not cap_auto, writeautomaticsub=cap_auto)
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
                f"Installed: {ytdlp_status(yt_dlp_version())}. Sites like Instagram break older yt-dlp "
                "versions often: if it is more than a week or two old, offer the user `pip install -U yt-dlp` "
                "and rerun first.\n"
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
    caps = None
    if cap_lang:
        sub = ((done or {}).get("requested_subtitles") or {}).get(cap_lang) or {}
        path = pathlib.Path(sub.get("filepath") or out / f"reel.{cap_lang}.vtt")
        if path.is_file() and path.stat().st_size > 0:
            caps = {"path": path, "lang": cap_lang, "auto": cap_auto}
    return video, meta, out, note, caps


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
def facts(video):
    """duration, audio presence, resolution, fps, codecs, bitrate, size: for downloads and local files alike"""
    r = sh(["ffprobe", "-v", "error", "-show_entries",
            "format=duration,bit_rate,size:stream=codec_type,codec_name,width,height,r_frame_rate,duration",
            "-of", "json", str(video)])
    try:
        j = json.loads(r.stdout or "{}")
    except ValueError:
        j = {}
    fmt, streams = j.get("format") or {}, j.get("streams") or []
    dur = None
    for v in [fmt.get("duration")] + [s.get("duration") for s in streams]:
        try:
            dur = float(v)
        except (TypeError, ValueError):
            continue
        if dur > 0:
            break
        dur = None
    vs = next((s for s in streams if s.get("codec_type") == "video"), {})
    au = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fps = None
    try:
        fps = round(float(fractions.Fraction(vs.get("r_frame_rate", ""))), 2) or None
    except (ValueError, ZeroDivisionError):
        pass

    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    size, rate = num(fmt.get("size")), num(fmt.get("bit_rate"))
    return {"duration": dur, "has_audio": au is not None, "width": vs.get("width"), "height": vs.get("height"),
            "fps": fps, "video_codec": vs.get("codec_name"), "audio_codec": (au or {}).get("codec_name"),
            "size_mb": round(size / 1e6, 2) if size else None, "kbps": round(rate / 1e3) if rate else None}


def cuts(video, thresh):
    """times where the picture changes a lot (hard cuts and big transitions); scores on a 360 px copy (fast)"""
    r = sh(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-an", "-vf",
            f"scale=360:-2,select='gt(scene,{thresh})',showinfo", "-f", "null", "-"])
    ts = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", r.stderr)]
    out = []
    for t in ts:                       # merge detections closer than 0.25 s (one transition)
        if not out or t - out[-1] > 0.25:
            out.append(t)
    return out


def loudness(video):
    """(integrated LUFS, [(t, momentary LUFS)] every 0.1 s)"""
    r = sh(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-map", "0:a:0?", "-af", "ebur128=framelog=info",
            "-f", "null", "-"])
    series = [(float(t), float(m)) for t, m in re.findall(r"t:\s*([0-9.]+)\s+TARGET.*?M:\s*(-?[0-9.]+)", r.stderr)]
    m = re.findall(r"I:\s+(-?[0-9.]+) LUFS", r.stderr)
    return (float(m[-1]) if m else None), series


# ---------------------------------------------------------------- frames (one ffmpeg pass per BATCH frames)
def grab(video, times, width, folder):
    """{t: path} for the first frame at or after each time; times past the end are left out"""
    folder.mkdir(parents=True, exist_ok=True)
    ts = sorted({round(max(t, 0.0), 3) for t in times})
    got = {}
    for b in range(0, len(ts), BATCH):
        part = ts[b:b + BATCH]
        terms = "+".join(f"gte(t,{t:.3f})*lt(prev_selected_t,{t:.3f})" for t in part)
        expr = f"if(isnan(prev_selected_t),gte(t,{part[0]:.3f}),{terms})"
        pat = folder / f"b{b // BATCH:02d}_%04d.jpg"
        for old in folder.glob(f"b{b // BATCH:02d}_*.jpg"):
            old.unlink()
        r = sh(["ffmpeg", "-nostdin", "-hide_banner", "-y", "-i", str(video), "-an", "-vf",
                f"select='{expr}',scale={width}:-2,showinfo", "-fps_mode", "passthrough", "-q:v", "3", str(pat)])
        sel = [float(m) for m in re.findall(r"pts_time:([0-9.]+)", r.stderr)]
        j = 0
        for t in part:                 # each wanted time -> the first selected frame at or after it
            while j < len(sel) and sel[j] < t - 1e-3:
                j += 1
            if j == len(sel):
                break
            p = folder / f"b{b // BATCH:02d}_{j + 1:04d}.jpg"
            if p.exists() and p.stat().st_size > 0:
                got[t] = p
    return got


def load(path, width):
    """the frame at `width` px, or None if it can't be read"""
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
    except OSError:                    # includes PIL.UnidentifiedImageError
        return None
    if im.width != width:
        im = im.resize((width, max(2, round(im.height * width / im.width))), Image.LANCZOS)
    return im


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


def per_sheet(tile_h, cols=COLS):
    """tiles per sheet so both sides stay under MAX_SIDE"""
    rows = max(1, min(MAX_ROWS, (MAX_SIDE - 6) // (tile_h + 6)))
    return cols * rows


def sheets(frames, shots, out, stem, tile_w=TILE_W, cols=COLS):
    """frames: {t: path}; shots: [(t, label)] -> one or more contact sheets"""
    tiles = []
    for t, lab in shots:
        p = frames.get(round(max(t, 0.0), 3))
        im = load(p, tile_w) if p else None
        if im is not None:
            tiles.append(label(im, lab))
    if not tiles:
        return []
    n = per_sheet(tiles[0].size[1], cols)
    paths = []
    for s in range(0, len(tiles), n):
        part = tiles[s:s + n]
        w, h = part[0].size
        c_n = min(cols, len(part))
        rows = (len(part) + c_n - 1) // c_n
        sheet = Image.new("RGB", (c_n * w + (c_n + 1) * 6, rows * h + (rows + 1) * 6), (40, 44, 52))
        for i, im in enumerate(part):
            r, c = divmod(i, c_n)
            sheet.paste(im, (6 + c * (w + 6), 6 + r * (h + 6)))
        p = out / f"{stem}_{s // n + 1}.jpg"
        sheet.save(p, quality=88)
        paths.append(p)
    return paths


# ---------------------------------------------------------------- on-screen text
def ocr_engine():
    import logging
    logging.getLogger("RapidOCR").setLevel(logging.ERROR)     # it warns on every frame without text
    try:
        from rapidocr import RapidOCR
    except ImportError:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            return None
    return RapidOCR()


def ocr_lines(engine, im, min_score=0.6):
    """text lines in one frame, top to bottom"""
    import numpy as np
    r = engine(np.asarray(im))
    if isinstance(r, tuple):                          # rapidocr_onnxruntime: (result, elapse)
        items = [(b, t, s) for b, t, s in (r[0] or [])]
    else:                                             # rapidocr >= 2: an output object
        txts = list(r.txts or ())
        boxes = list(r.boxes) if getattr(r, "boxes", None) is not None else [None] * len(txts)
        items = list(zip(boxes, txts, list(r.scores or [1.0] * len(txts))))
    keep = [(float(b[0][1]) if b is not None else 0.0, t.strip()) for b, t, s in items
            if t and t.strip() and float(s) >= min_score and not NUMBER.match(t.strip())]
    lines = []
    for _, t in sorted(keep):          # top to bottom, each line once
        if t not in lines:
            lines.append(t)
    return lines


def merge_spans(samples, step):
    """[(t, text)] -> [(start, end, text)], joining neighbours that read the same (OCR jitters a little)"""
    spans = []
    for t, text in samples:
        if not text:
            continue
        if spans and t - spans[-1][1] <= step + 1e-6 and \
                difflib.SequenceMatcher(None, spans[-1][2].lower(), text.lower()).ratio() >= 0.8:
            spans[-1][1] = t
        else:
            spans.append([t, t, text])
    return [(a, b + step, x) for a, b, x in spans]


# ---------------------------------------------------------------- transcript and pacing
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


def transcribe(audio, model_name):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None, "faster-whisper is not installed (pip install faster-whisper)"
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
             "words": [{"w": w.word.strip(), "t": round(w.start, 2), "e": round(w.end, 2)} for w in (s.words or [])]}
            for s in segs]
    return rows, f"{info.language} (p={info.language_probability:.2f}, model {name})"


def vtt_time(s):
    parts = [float(x) for x in s.replace(",", ".").split(":")]
    while len(parts) < 3:
        parts.insert(0, 0.0)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


VTT_TS = r"(?:\d+:)?\d{2}:\d{2}[.,]\d{3}"


def read_vtt(path):
    """WebVTT -> transcript rows like Whisper's. YouTube's auto captions carry a time for every word
    (<00:00:01.234> tags) and repeat each line in the next cue; both are handled."""
    text = pathlib.Path(path).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    rows = []
    for block in re.split(r"\n\n+", text):     # only a truly empty line ends a cue (YouTube puts " " inside one)
        lines = block.strip().splitlines()
        k = next((i for i, l in enumerate(lines) if "-->" in l), None)
        m = re.search(rf"({VTT_TS})\s*-->\s*({VTT_TS})", lines[k]) if k is not None else None
        if not m:
            continue
        start, end = vtt_time(m.group(1)), vtt_time(m.group(2))
        body = [l for l in lines[k + 1:] if l.strip()]
        tagged = [l for l in body if re.search(r"<\d{2}:\d{2}", l)]
        words = []
        if tagged:                     # the new words of an auto-caption cue, each with its own time
            t = start
            for i, chunk in enumerate(re.split(rf"<({VTT_TS})>", tagged[-1])):
                if i % 2:
                    t = vtt_time(chunk)
                    continue
                for tok in re.sub(r"<[^>]+>", "", chunk).split():
                    words.append({"w": tok, "t": round(t, 2)})
            line = " ".join(w["w"] for w in words)
        else:
            line = re.sub(r"<[^>]+>", "", " ".join(body)).strip()
        line = re.sub(r"\s+", " ", line).strip()
        if not line or (rows and rows[-1]["text"].endswith(line)):   # empty, or the repeated previous line
            continue
        rows.append({"start": round(start, 2), "end": round(end, 2), "text": line, "words": words})
    for r in rows:
        ws = r["words"]
        for i, w in enumerate(ws):
            w["e"] = ws[i + 1]["t"] if i + 1 < len(ws) else r["end"]
    return rows


def pacing(rows, min_pause=0.5):
    """words per minute over the speaking time, time of the first word, and the pauses.
    Uses word timings when there are any (Whisper, auto captions), otherwise the caption lines."""
    words = [w for r in rows or [] for w in r.get("words") or []]
    if len(words) < 2 and rows:
        n = sum(len(r["text"].split()) for r in rows)
        if n < 2:
            return None
        start, end = rows[0]["start"], max(r["end"] for r in rows)
        span = max(end - start, 0.1)
        pauses = [(round(a["end"], 2), round(b["start"] - a["end"], 2)) for a, b in zip(rows, rows[1:])
                  if b["start"] - a["end"] >= min_pause]
        return {"first_word": round(start, 2), "words": n, "speech_s": round(span, 1),
                "wpm": round(n / span * 60), "pauses": pauses}
    if len(words) < 2:
        return None
    start = words[0]["t"]
    end = max(w.get("e", w["t"]) for w in words)
    span = max(end - start, 0.1)
    pauses = []
    for a, b in zip(words, words[1:]):
        gap = b["t"] - a.get("e", a["t"])
        if gap >= min_pause:
            pauses.append((round(a.get("e", a["t"]), 2), round(gap, 2)))
    return {"first_word": round(start, 2), "words": len(words), "speech_s": round(span, 1),
            "wpm": round(len(words) / span * 60), "pauses": pauses}


# ---------------------------------------------------------------- beats
def beats(audio, sr=16000, hop=256, n_fft=1024):
    """steady-tempo beat grid from spectral flux: {'bpm', 'beats', 'strength'} or None"""
    import numpy as np
    if audio.size < sr * 3:
        return None
    n = 1 + (audio.size - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n)[:, None]
    spec = np.log1p(np.abs(np.fft.rfft(audio[idx] * np.hanning(n_fft), axis=1)) * 10)
    flux = np.maximum(spec[1:] - spec[:-1], 0).sum(axis=1)
    env = np.concatenate([[0.0], flux])
    env = env - np.convolve(env, np.ones(16) / 16, mode="same")        # remove the slow loudness trend
    env = np.maximum(env, 0)
    if env.max() <= 0:
        return None
    fr = sr / hop
    x = env - env.mean()
    ac = np.correlate(x, x, mode="full")[len(x) - 1:]
    lo, hi = int(fr * 60 / 180), int(fr * 60 / 60)                     # 60-180 BPM
    if hi + 1 >= len(ac):
        return None
    lags = np.arange(lo, hi + 1)
    weight = np.exp(-0.5 * (np.log2(lags / (fr * 60 / 120)) / 1.0) ** 2)   # mild preference for ~120 BPM
    k = lo + int(np.argmax(ac[lo:hi + 1] * weight))
    a, b, c = ac[k - 1], ac[k], ac[k + 1] if k + 1 < len(ac) else ac[k]
    shift = 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) != 0 else 0.0
    rough = (k + max(-0.5, min(0.5, shift))) / fr                          # seconds per beat
    centre = n_fft / 2 / sr                    # frame i covers i*hop .. i*hop+n_fft: time it at its centre
    frames_t = np.arange(len(env)) / fr + centre
    dur = len(audio) / sr
    best, phase, period = -1.0, 0.0, rough
    for p in rough * (1 + np.linspace(-0.02, 0.02, 41)):                   # fine-tune tempo and phase together
        for ph in np.arange(0, p, p / 48):
            grid = np.arange(ph, dur, p)
            s = np.interp(grid, frames_t, env).sum() / max(len(grid), 1)
            if s > best:
                best, phase, period = s, ph, p
    grid = np.arange(phase, dur, period)
    strength = float(best / (env.mean() + 1e-9))
    return {"bpm": round(60 / period, 1), "beats": [round(float(t), 3) for t in grid], "strength": round(strength, 2)}


def cut_alignment(cut_ts, beat_ts, period):
    if not cut_ts or not beat_ts:
        return None
    on = sum(1 for c in cut_ts if min(abs(c - b) for b in beat_ts) <= ON_BEAT)
    return {"on_beat": on, "cuts": len(cut_ts), "chance": round(min(1.0, 2 * ON_BEAT / period), 2)}


def loudness_graph(series, cut_ts, beat_ts, D, path, w=1400, h=420):
    """momentary loudness over time; red lines = cuts, ticks = beats"""
    im = Image.new("RGB", (w, h), (24, 26, 32))
    d = ImageDraw.Draw(im)
    f = font(16)
    L, R, T, B = 60, w - 20, 20, h - 50
    lo, hi = -50.0, 0.0
    X = lambda t: L + (R - L) * t / D
    Y = lambda v: B - (B - T) * (min(max(v, lo), hi) - lo) / (hi - lo)
    for v in range(-50, 1, 10):
        d.line([(L, Y(v)), (R, Y(v))], fill=(50, 54, 62))
        d.text((6, Y(v) - 9), f"{v}", fill=(150, 150, 150), font=f)
    step = 5 if D <= 90 else 15
    for s in range(0, int(D) + 1, step):
        d.text((X(s) - 10, B + 8), mmss(s)[:-2], fill=(150, 150, 150), font=f)
    for c in cut_ts:
        d.line([(X(c), T), (X(c), B)], fill=(220, 70, 70), width=2)
    for bt in beat_ts:
        d.line([(X(bt), B - 8), (X(bt), B)], fill=(120, 200, 255), width=1)
    pts = [(X(t), Y(m)) for t, m in series if t <= D]
    if len(pts) > 1:
        d.line(pts, fill=(255, 210, 80), width=2)
    d.text((L, h - 22), "momentary loudness (LUFS)   red = cuts   blue ticks = beats", fill=(200, 200, 200), font=f)
    im.save(path, quality=90)
    return path


# ---------------------------------------------------------------- report helpers
def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def cell(v):
    """safe inside a markdown table cell"""
    return re.sub(r"\s*[\r\n]+\s*", " ", str(v)).replace("|", "\\|")


def clean(out):
    """drop output from an earlier run in the same folder (the downloaded video stays)"""
    shutil.rmtree(out / "frames", ignore_errors=True)
    for pat in ("shots_*.jpg", "timeline_*.jpg", "hook_*.jpg", "loudness.png", "report.md", "report.json",
                "transcript.json"):
        for p in out.glob(pat):
            p.unlink()


# ---------------------------------------------------------------- reuse earlier runs
def source_key(src, item=1):
    """the same reel always gets the same key: share/tracking parameters dropped, a file by path+size+mtime"""
    p = pathlib.Path(src)
    if p.is_file():
        st = p.stat()
        return f"file:{p.resolve()}|{st.st_size}|{int(st.st_mtime)}"
    u = urllib.parse.urlsplit(src.strip())
    host = re.sub(r"^(www|m|mobile)\.", "", u.netloc.lower())
    key = host + u.path.rstrip("/")
    if host.endswith("youtube.com") and u.path == "/watch":
        key += "?v=" + urllib.parse.parse_qs(u.query).get("v", [""])[0]
    return key + (f"#item{item}" if item != 1 else "")


def index_path():
    return default_base() / "index.json"


def read_index():
    try:
        return json.loads(index_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember(key, report):
    idx = read_index()
    idx[key] = str(report)
    index_path().parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(idx, indent=1), encoding="utf-8")
    os.replace(tmp, index_path())


def options_of(a):
    return {"scene": a.scene, "transcript": not a.no_transcript, "ocr": not a.no_ocr, "whisper": a.whisper}


def reusable(key, a):
    """an earlier report.json for this source, made with at least what is asked now; else None"""
    rep = read_index().get(key)
    if a.fresh or not rep or not pathlib.Path(rep).is_file():
        return None
    try:
        data = load_report(rep)
    except (OSError, ValueError):
        return None
    old, now = data.get("options") or {}, options_of(a)
    if old.get("scene") != now["scene"] or old.get("whisper", False) != now["whisper"]:
        return None
    if (now["transcript"] and not old.get("transcript")) or (now["ocr"] and not old.get("ocr")):
        return None
    return data


# ---------------------------------------------------------------- one video
def analyse(src, a, base=None):
    """reuse an earlier analysis of the same source when there is one, else analyse it"""
    key = source_key(src, a.item)
    data = reusable(key, a)
    if data:
        print(f"reusing the earlier analysis of {src} (use --fresh to redo it)", file=sys.stderr, flush=True)
        return data
    data = analyse_new(src, a, base)
    remember(key, pathlib.Path(data["report"]).with_name("report.json"))
    return data


def analyse_new(src, a, base=None):
    """download (if a link), analyse, write report.md + report.json; returns the report dict"""
    note, downloaded, caps = "", False, None
    if pathlib.Path(src).is_file():
        p = pathlib.Path(src).resolve()
        video, meta = p, {}
        sid = safe_id(p.stem) + "_" + hashlib.sha1(str(p).encode("utf-8")).hexdigest()[:6]
        out = pathlib.Path(a.out) if a.out and base is None else (base or default_base()) / sid
        out.mkdir(parents=True, exist_ok=True)
    else:
        video, meta, out, note, caps = fetch(src, a.out if base is None else None, a.cookies, a.item, base,
                                             captions=not (a.no_transcript or a.whisper))
        sid, downloaded = out.name, True
    if not video or not video.exists():
        raise SystemExit("DOWNLOAD_FAILED: no video file was written")
    clean(out)

    fx = facts(video)
    D, has_audio = fx["duration"], fx["has_audio"]
    if not D and meta.get("duration"):
        D = float(meta["duration"])
    if not D or D <= 0:
        raise SystemExit(f"BAD_VIDEO: could not read a duration from {video}")
    cut_ts = cuts(video, a.scene)
    shots_len = [b - a_ for a_, b in zip([0.0] + cut_ts, cut_ts + [D])]

    # what to look at: every shot, a timeline, a hook close-up, and frames for OCR; all grabbed in one pass
    last = max(D - 0.1, 0)
    cut_shots = [(0.05, "0:00.0 start")] + [(min(t + 0.08, last), f"{mmss(t)} cut") for t in cut_ts]
    tl, t = [], 0.0
    while t < D - 0.05:                # every 0.5 s for 3 s, then 1 s (2 s past 60 s)
        tl.append((t, mmss(t)))
        t += 0.5 if t < 3 else (1.0 if t < 60 else 2.0)
    hook = [(i * 0.25, f"0:{i * 0.25:05.2f}") for i in range(8) if i * 0.25 < D - 0.05]
    engine = None if a.no_ocr else ocr_engine()
    ocr_step = 1.0
    ocr_ts = [x * ocr_step + 0.5 for x in range(int(D / ocr_step) + 1) if x * ocr_step + 0.5 < D] if engine else []
    width = OCR_W if engine else HOOK_W
    frames = grab(video, [x for x, _ in cut_shots + tl + hook] + ocr_ts, width, out / "frames")
    s_cuts = sheets(frames, cut_shots, out, "shots")
    s_time = sheets(frames, tl, out, "timeline")
    s_hook = sheets(frames, hook, out, "hook", HOOK_W, HOOK_COLS)

    ocr, ocr_note = [], "skipped (--no-ocr)" if a.no_ocr else ("rapidocr is not installed (pip install rapidocr onnxruntime)"
                                                               if engine is None else "every 1 s")
    if engine:
        samples = []
        for t in ocr_ts:
            p = frames.get(round(t, 3))
            im = load(p, OCR_W) if p else None
            samples.append((t, " / ".join(ocr_lines(engine, im)) if im is not None else ""))
        ocr = merge_spans(samples, ocr_step)

    rows, lang, pace, beat, align, lufs, series, graph = None, "skipped", None, None, None, None, [], None
    if has_audio:
        audio = audio_array(video)
        if not a.no_transcript:
            if caps:
                rows = read_vtt(caps["path"]) or None
                lang = f"{caps['lang']} (the site's own {'auto-generated ' if caps['auto'] else ''}captions)"
            if rows is None:           # no captions on the site: transcribe locally
                rows, lang = transcribe(audio, a.model)
            pace = pacing(rows)
        lufs, series = loudness(video)
        try:
            beat = beats(audio)
        except (MemoryError, ValueError):
            beat = None
        if beat:
            align = cut_alignment(cut_ts, beat["beats"], 60 / beat["bpm"])
        graph = loudness_graph(series, cut_ts, beat["beats"] if beat else [], D, out / "loudness.png")
    else:
        lang = "no audio track"

    steady = bool(beat and beat["strength"] >= STEADY)   # speech alone scores ~2.5, music ~4+
    hook_text = next((x for s, _, x in ocr if s <= 2.0), None) or (rows[0]["text"] if rows else None)
    summary = {"id": sid, "title": meta.get("title") or sid, "url": meta.get("webpage_url") or str(src),
               "duration": round(D, 1), "cuts": len(cut_ts), "cuts_per_s": round(len(cut_ts) / D, 2),
               "median_shot": round(sorted(shots_len)[len(shots_len) // 2], 1), "lufs": lufs,
               "bpm": beat["bpm"] if steady else None, "speech": bool(rows), "wpm": pace["wpm"] if pace else None,
               "hook_text": hook_text, "music": " - ".join(x for x in (meta.get("track"), meta.get("artist")) if x) or None,
               "likes": meta.get("like_count"), "comments": meta.get("comment_count"), "views": meta.get("view_count")}

    # ---- report.md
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
    L += ["## Video", "- " + ", ".join(x for x in [
        f"{fx['width']}x{fx['height']}" if fx["width"] else None, f"{fx['fps']} fps" if fx["fps"] else None,
        fx["video_codec"], f"audio {fx['audio_codec']}" if has_audio else "no audio track",
        f"{fx['kbps']} kb/s" if fx["kbps"] else None, f"{fx['size_mb']} MB" if fx["size_mb"] else None] if x), ""]
    L += ["## Edit", f"- duration: {D:.1f} s; {len(cut_ts)} cuts -> {len(cut_ts) + 1} shots; "
          f"{len(cut_ts) / D:.2f} cuts/s; median shot {summary['median_shot']:.1f} s",
          "- cut times: " + (", ".join(mmss(t) for t in cut_ts) if cut_ts else "none (one continuous shot)"), ""]
    L += ["## Audio"]
    if not has_audio:
        L.append("- no audio track")
    else:
        if summary["music"]:
            L.append(f"- music (from the post): {summary['music']}")
        L.append(f"- integrated loudness: {lufs} LUFS" if lufs is not None else "- loudness: not measured")
        if beat and steady:
            L.append(f"- tempo: {beat['bpm']} BPM (beat strength {beat['strength']})")
            if align:
                L.append(f"- cuts on the beat: {align['on_beat']} of {align['cuts']} within {int(ON_BEAT * 1000)} ms "
                         f"(chance would be about {int(align['chance'] * 100)}%)")
        else:
            L.append("- tempo: no steady beat found" + (f" (strength {beat['strength']})" if beat else ""))
        if graph:
            L.append(f"- loudness over time (read it): `{graph}`")
    L.append("")
    L += ["## Transcript", f"language: {lang}", ""]
    if rows:
        L += [f"- [{mmss(r['start'])}-{mmss(r['end'])}] {r['text']}" for r in rows]
    elif rows is not None:
        L.append("(no speech detected: music / sound only)")
    if pace:
        L += ["", "## Speech pacing",
              f"- first word at {mmss(pace['first_word'])}; {pace['wpm']} words per minute "
              f"({pace['words']} words over {pace['speech_s']} s)",
              "- pauses of 0.5 s or more: " + (", ".join(f"{mmss(t)} ({g} s)" for t, g in pace["pauses"])
                                              if pace["pauses"] else "none")]
    L += ["", "## On-screen text (OCR)", f"({ocr_note}; check it against the frames, OCR misreads stylised text)", ""]
    if ocr:
        L += [f"- [{mmss(s)}-{mmss(min(e, D))}] {x}" for s, e, x in ocr]
    elif engine:
        L.append("(no text found)")
    L += ["", "## Look at these (Read each image)"]
    L += [f"- hook close-up (every 0.25 s for the first 2 s): `{p}`" for p in s_hook]
    L += [f"- shots (one frame per shot, labelled with its cut time): `{p}`" for p in s_cuts]
    L += [f"- timeline (0.5 s steps in the first 3 s, then 1 s): `{p}`" for p in s_time]
    if not (s_cuts or s_time or s_hook):
        L.append("- (no frames could be extracted)")
    if a.clean and downloaded:
        L.append("- video: deleted (--clean)")
    else:
        L.append(f"- video: `{video}`")
    rep = out / "report.md"
    rep.write_text("\n".join(L) + "\n", encoding="utf-8")

    data = {"summary": summary, "meta": meta, "video": fx, "note": note, "options": options_of(a),
            "edit": {"cuts": cut_ts, "shot_lengths": [round(x, 2) for x in shots_len]},
            "audio": {"lufs": lufs, "beat": beat, "steady_beat": steady, "cut_alignment": align,
                      "loudness": [[t, m] for t, m in series][::5]},
            "transcript": rows, "language": lang, "pacing": pace,
            "on_screen_text": [{"start": s, "end": min(e, D), "text": x} for s, e, x in ocr],
            "sheets": {"hook": [str(p) for p in s_hook], "shots": [str(p) for p in s_cuts],
                       "timeline": [str(p) for p in s_time], "loudness": str(graph) if graph else None},
            "report": str(rep)}
    (out / "report.json").write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    if rows is not None:
        (out / "transcript.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    if a.clean:                        # keep the report and sheets; drop the frames and a downloaded video
        shutil.rmtree(out / "frames", ignore_errors=True)
        if downloaded:
            for p in out.glob("reel.*"):
                p.unlink()
    return data


# ---------------------------------------------------------------- compare
def load_report(path):
    p = pathlib.Path(path)
    p = p / "report.json" if p.is_dir() else p
    return json.loads(p.read_text(encoding="utf-8"))


def compare(reports, path):
    def f(v, fmt="{}"):
        return "-" if v in (None, "") else fmt.format(v)
    L = ["# Reel comparison", "",
         "| reel | length | cuts/s | median shot | hook (first 2 s) | audio | wpm | likes | comments | views |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for r in reports:
        s = r["summary"]
        audio = ("voice" if s["speech"] else "music/sound") + (f", {s['lufs']} LUFS" if s.get("lufs") is not None else "") \
            + (f", {s['bpm']} BPM" if s.get("bpm") else "") + (f", {s['music']}" if s.get("music") else "")
        hook = (s.get("hook_text") or "-")[:80]
        L.append("| " + " | ".join(cell(x) for x in [
            f"[{s['title'][:40]}]({s['url']})" if str(s["url"]).startswith("http") else s["title"][:40],
            f"{s['duration']} s", s["cuts_per_s"], f"{s['median_shot']} s", hook, audio,
            f(s.get("wpm")), f(s.get("likes")), f(s.get("comments")), f(s.get("views"))]) + " |")
    L += ["", "Reports: " + ", ".join(f"`{r['report']}`" for r in reports)]
    path.write_text("\n".join(L) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src", nargs="*", help="one or more links or video files")
    ap.add_argument("--out", help="output folder (default: <system temp>/reel-watch/<id>); with several links, the parent folder")
    ap.add_argument("--model", default="base", help="whisper model: tiny, base, small, medium, large-v3, turbo ...")
    ap.add_argument("--item", type=int, default=1, help="which video of a carousel post (1-based)")
    ap.add_argument("--cookies-from-browser", dest="cookies")
    ap.add_argument("--scene", type=float, default=0.30, help="cut sensitivity (lower = more cuts)")
    ap.add_argument("--no-transcript", action="store_true")
    ap.add_argument("--whisper", action="store_true", help="transcribe with Whisper even when the site has captions")
    ap.add_argument("--fresh", action="store_true", help="analyse again even if this link or file was done before")
    ap.add_argument("--no-ocr", action="store_true", help="skip reading on-screen text")
    ap.add_argument("--clean", action="store_true", help="after the report, delete the downloaded video and the frames")
    ap.add_argument("--compare", nargs="+", metavar="REPORT", help="compare earlier runs (report folders or report.json)")
    a = ap.parse_args()
    if not a.src and not a.compare:
        ap.error("give a link or video file, or --compare")

    if a.src:
        missing = [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]
        if missing:
            raise SystemExit(f"MISSING: {' and '.join(missing)} not found on PATH. Install ffmpeg (https://ffmpeg.org/download.html).")

    reports = [load_report(p) for p in a.compare or []]
    if len(a.src) == 1 and not a.compare:
        print(analyse(a.src[0], a)["report"])
        return
    base = pathlib.Path(a.out) if a.out else default_base()
    failed = 0
    for s in a.src:                    # one link at a time
        try:
            r = analyse(s, a, base)
            reports.append(r)
            print(r["report"], flush=True)
        except SystemExit as e:
            failed += 1
            print(f"{s}: {e}", file=sys.stderr, flush=True)
    if len(reports) < 2:
        raise SystemExit("DOWNLOAD_FAILED: fewer than two reels to compare")
    key = hashlib.sha1("|".join(r["summary"]["id"] for r in reports).encode()).hexdigest()[:8]
    base.mkdir(parents=True, exist_ok=True)
    print(compare(reports, base / f"compare_{key}.md"))


if __name__ == "__main__":
    main()
