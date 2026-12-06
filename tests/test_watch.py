"""Offline tests: build a tiny video with ffmpeg (3 hard cuts, a tone), run watch.py on it, check the report.
No network and no whisper model needed (--no-transcript)."""
import json, os, pathlib, shutil, subprocess, sys, time, types, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "reel-watch" / "scripts" / "watch.py"
OUT = ROOT / "tests" / "_out"
sys.path.insert(0, str(SCRIPT.parent))
import watch  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

HAVE_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


def make_video(path, audio=True):
    """4 s, 9:16, solid colour changes every second (3 cuts), 440 Hz tone"""
    colours = ["red", "blue", "green", "white"]
    inputs, chain = [], ""
    for i, c in enumerate(colours):
        inputs += ["-f", "lavfi", "-i", f"color=c={c}:s=180x320:d=1:r=30"]
        chain += f"[{i}:v]"
    amap = []
    if audio:
        inputs += ["-f", "lavfi", "-i", "sine=frequency=440:duration=4"]
        amap = ["-map", f"{len(colours)}:a", "-c:a", "aac", "-shortest"]
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *inputs, "-filter_complex",
                    f"{chain}concat=n={len(colours)}:v=1:a=0[v]", "-map", "[v]", *amap,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)], check=True)


TMP = OUT / "tmp"                      # the runs' temp folder (and reuse index), never the real one


def run_script(*args):
    TMP.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TMP=str(TMP), TEMP=str(TMP), TMPDIR=str(TMP))
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True, env=env)


AUTO_VTT = """WEBVTT
Kind: captions
Language: en

00:00:00.400 --> 00:00:02.000 align:start position:0%
 
what<00:00:00.800><c> is</c><00:00:01.100><c> gradient</c><00:00:01.600><c> descent</c>

00:00:02.000 --> 00:00:02.010 align:start position:0%
what is gradient descent


00:00:02.010 --> 00:00:04.000 align:start position:0%
what is gradient descent
let's<00:00:03.200><c> understand</c>
"""

PLAIN_VTT = """WEBVTT

1
00:00:00.500 --> 00:00:02.000
Hello there.

2
00:00:03.000 --> 00:00:04.500
<i>Second line</i> here.
"""


class Pure(unittest.TestCase):
    def test_mmss(self):
        self.assertEqual(watch.mmss(0), "0:00.0")
        self.assertEqual(watch.mmss(75.25), "1:15.2")

    def test_login_wall_only_for_logins(self):
        ig, yt = "https://www.instagram.com/reel/abc/", "https://www.youtube.com/watch?v=x"
        self.assertEqual(watch.classify_error(ig, "Requested content is not available, rate-limit reached or login required"), "LOGIN_WALL")
        self.assertEqual(watch.classify_error(yt, "Sign in to confirm you're not a bot. Use --cookies-from-browser"), "LOGIN_WALL")
        self.assertEqual(watch.classify_error(yt, "The uploader has not made this video available in your country"), "DOWNLOAD_FAILED")
        self.assertEqual(watch.classify_error(yt, "Video unavailable. This video is not available"), "DOWNLOAD_FAILED")

    def test_model_ladder(self):
        self.assertEqual(watch.model_ladder("base"), ["base", "tiny"])
        self.assertEqual(watch.model_ladder("medium"), ["medium", "small", "base", "tiny"])
        self.assertEqual(watch.model_ladder("large-v3"), ["large-v3", "small", "base", "tiny"])
        self.assertEqual(watch.model_ladder("tiny"), ["tiny"])

    def test_pick_video_skips_metadata_and_parts(self):
        d = OUT / "pick"
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        for n in ("reel.info.json", "reel.f137.mp4", "reel.webm"):
            (d / n).write_bytes(b"x")
        self.assertEqual(watch.pick_video(d).name, "reel.webm")
        (d / "reel.mp4").write_bytes(b"x")
        self.assertEqual(watch.pick_video(d).name, "reel.mp4")

    def test_report_cells_and_date(self):
        self.assertEqual(watch.cell("a | b\nc"), "a \\| b c")
        self.assertEqual(watch.meta_from({"upload_date": "20251203"})["upload_date"], "2025-12-03")

    def test_sheets_fit_model_limit(self):
        for tile_h in (427, 240, 135):          # 9:16, 1:1, 16:9 tiles
            n = watch.per_sheet(tile_h)
            rows = n // watch.COLS
            self.assertLessEqual(rows * (tile_h + 6) + 6, watch.MAX_SIDE)
            self.assertLessEqual(watch.COLS * (watch.TILE_W + 6) + 6, watch.MAX_SIDE)


class Signals(unittest.TestCase):
    def test_pacing(self):
        rows = [{"words": [{"w": "a", "t": 0.4, "e": 0.6}, {"w": "b", "t": 0.7, "e": 1.0},
                           {"w": "c", "t": 2.0, "e": 2.4}, {"w": "d", "t": 2.5, "e": 3.4}]}]
        p = watch.pacing(rows)
        self.assertEqual(p["first_word"], 0.4)
        self.assertEqual(p["wpm"], 80)                               # 4 words over 3.0 s
        self.assertEqual(p["pauses"], [(1.0, 1.0)])
        self.assertIsNone(watch.pacing([]))

    def test_beats_on_a_click_track(self):
        import numpy as np
        sr = 16000
        audio = np.zeros(sr * 12, dtype=np.float32)
        rng = np.random.default_rng(0)
        for t in np.arange(0.25, 12, 0.5):                           # 120 BPM
            i = int(t * sr)
            audio[i:i + 160] = rng.uniform(-0.8, 0.8, 160)
        b = watch.beats(audio)
        self.assertAlmostEqual(b["bpm"], 120, delta=2)
        self.assertGreater(b["strength"], watch.STEADY)
        near = [min(abs(x - t) for x in b["beats"]) for t in np.arange(1.25, 11, 0.5)]
        self.assertLess(max(near), 0.05)
        al = watch.cut_alignment([1.26, 3.0, 5.74], b["beats"], 0.5)
        self.assertEqual((al["on_beat"], al["cuts"]), (2, 3))

    def test_read_auto_captions_with_word_times(self):
        p = OUT / "auto.vtt"
        OUT.mkdir(parents=True, exist_ok=True)
        p.write_text(AUTO_VTT, encoding="utf-8")
        rows = watch.read_vtt(p)
        self.assertEqual([r["text"] for r in rows], ["what is gradient descent", "let's understand"])
        self.assertEqual([w["t"] for w in rows[0]["words"]], [0.4, 0.8, 1.1, 1.6])
        self.assertEqual(rows[1]["words"][1], {"w": "understand", "t": 3.2, "e": 4.0})

    def test_read_plain_captions_and_pace_them(self):
        p = OUT / "plain.vtt"
        OUT.mkdir(parents=True, exist_ok=True)
        p.write_text(PLAIN_VTT, encoding="utf-8")
        rows = watch.read_vtt(p)
        self.assertEqual([r["text"] for r in rows], ["Hello there.", "Second line here."])
        pace = watch.pacing(rows)                                    # no word times: uses the lines
        self.assertEqual((pace["words"], pace["first_word"], pace["pauses"]), (5, 0.5, [(2.0, 1.0)]))

    def test_pick_captions(self):
        self.assertEqual(watch.pick_captions({"language": "en", "subtitles": {"en": [1]},
                                              "automatic_captions": {"en": [1]}}), ("en", False))
        self.assertEqual(watch.pick_captions({"language": "hi", "automatic_captions": {"en": [1], "hi-orig": [1]}}),
                         ("hi-orig", True))
        self.assertEqual(watch.pick_captions({"subtitles": {"live_chat": [1]}}), (None, False))
        self.assertEqual(watch.pick_captions({}), (None, False))

    def test_source_keys(self):
        k = watch.source_key
        self.assertEqual(k("https://www.instagram.com/reel/ABC/?igsh=xyz"), k("https://instagram.com/reel/ABC"))
        self.assertEqual(k("https://m.youtube.com/watch?v=Q1&t=30s"), "youtube.com/watch?v=Q1")
        self.assertNotEqual(k("https://www.youtube.com/watch?v=Q1"), k("https://www.youtube.com/watch?v=Q2"))
        self.assertNotEqual(k("https://instagram.com/p/C/", 2), k("https://instagram.com/p/C/", 1))

    def test_merge_spans(self):
        spans = watch.merge_spans([(0.5, "WHAT IS RAG"), (1.5, "WHAT IS RAG?"), (2.5, ""), (3.5, "Step 1")], 1.0)
        self.assertEqual(spans, [(0.5, 2.5, "WHAT IS RAG"), (3.5, 4.5, "Step 1")])


def has_ocr():
    try:
        import rapidocr  # noqa: F401
        return True
    except ImportError:
        return False


class OnScreenText(unittest.TestCase):
    def test_reads_burned_in_text(self):
        d = OUT / "ocr"
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        for i, word in enumerate(["HELLO WORLD", "HELLO WORLD", "GOODBYE NOW"]):
            im = Image.new("RGB", (720, 1280), (20, 20, 30))
            ImageDraw.Draw(im).text((90, 560), word, fill=(255, 255, 255), font=watch.font(90))
            im.save(d / f"f{i}.png")
        video = d / "text.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-framerate", "1", "-i", str(d / "f%d.png"),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30", str(video)], check=True)
        r = run_script(video, "--out", d / "run", "--no-transcript")
        self.assertEqual(r.returncode, 0, r.stderr)
        if not has_ocr():                      # optional dependency: the run must still work and say why
            self.assertIn("rapidocr is not installed", (d / "run" / "report.md").read_text(encoding="utf-8"))
            return
        spans = json.loads((d / "run" / "report.json").read_text(encoding="utf-8"))["on_screen_text"]
        texts = [x["text"].upper() for x in spans]
        self.assertTrue(any("HELLO" in t for t in texts), texts)
        self.assertTrue(any("GOODBYE" in t for t in texts), texts)
        self.assertLess(spans[0]["start"], 1.0)


class FakeYDL:
    """stands in for yt_dlp.YoutubeDL: INFO[url] is what extract_info returns; downloads copy CLIP"""
    INFO, CLIP = {}, None

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        v = self.INFO[url]
        if isinstance(v, Exception):
            raise v
        return v

    def process_ie_result(self, entry, download=True):
        dest = pathlib.Path(self.opts["outtmpl"].replace("%(ext)s", "mp4"))
        shutil.copy(self.CLIP, dest)
        (dest.parent / "marker.txt").write_text(entry["id"])
        done = {"requested_downloads": [{"filepath": str(dest)}]}
        for lang in self.opts.get("subtitleslangs") or []:          # captions come down with the video
            sub = dest.parent / f"reel.{lang}.vtt"
            sub.write_text(AUTO_VTT, encoding="utf-8")
            done["requested_subtitles"] = {lang: {"filepath": str(sub)}}
            (dest.parent / "sub_opts.json").write_text(json.dumps(
                {k: self.opts.get(k) for k in ("writesubtitles", "writeautomaticsub")}))
        return done


class Fetch(unittest.TestCase):
    def setUp(self):
        d = OUT / "fetch"
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        FakeYDL.CLIP = d / "clip.mp4"
        make_video(FakeYDL.CLIP)
        self.tmp = d / "tmp"
        fake = types.ModuleType("yt_dlp")
        fake.YoutubeDL = FakeYDL
        self.patches = [mock.patch.dict(sys.modules, {"yt_dlp": fake}),
                        mock.patch.object(watch.tempfile, "gettempdir", return_value=str(self.tmp))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_each_link_gets_its_own_folder(self):
        FakeYDL.INFO = {"https://youtu.be/AAA": {"id": "AAA"}, "https://x.com/u/status/123": {"id": "123"}}
        _, _, out1, _, _ = watch.fetch("https://youtu.be/AAA", None)
        _, _, out2, _, _ = watch.fetch("https://x.com/u/status/123", None)
        self.assertNotEqual(out1, out2)
        self.assertEqual((out1 / "marker.txt").read_text(), "AAA")
        self.assertEqual((out2 / "marker.txt").read_text(), "123")

    def test_carousel_picks_one_video_and_keeps_stats(self):
        FakeYDL.INFO = {"https://www.instagram.com/p/CAR/": {
            "_type": "playlist", "id": "CAR", "like_count": 42, "description": "cap",
            "entries": [{"id": "img", "vcodec": "none"}, {"id": "v1"}, {"id": "v2"}]}}
        video, meta, out, note, _ = watch.fetch("https://www.instagram.com/p/CAR/", None, item=2)
        self.assertEqual((out / "marker.txt").read_text(), "v2")
        self.assertEqual(meta["like_count"], 42)
        self.assertIn("2 videos", note)
        self.assertTrue(video.is_file())

    def test_site_captions_come_with_the_video(self):
        FakeYDL.INFO = {"https://youtu.be/CAP": {"id": "CAP", "language": "en", "automatic_captions": {"en": [1]}}}
        _, _, out, _, caps = watch.fetch("https://youtu.be/CAP", None)
        self.assertEqual((caps["lang"], caps["auto"]), ("en", True))
        self.assertEqual(json.loads((out / "sub_opts.json").read_text()),
                         {"writesubtitles": False, "writeautomaticsub": True})
        FakeYDL.INFO = {"https://youtu.be/NOCAP": {"id": "NOCAP"}}
        self.assertIsNone(watch.fetch("https://youtu.be/NOCAP", None)[4])
        FakeYDL.INFO = {"https://youtu.be/CAP2": {"id": "CAP2", "subtitles": {"en": [1]}}}
        self.assertIsNone(watch.fetch("https://youtu.be/CAP2", None, captions=False)[4])   # --whisper

    def test_geo_block_is_not_a_login_wall(self):
        FakeYDL.INFO = {"https://www.youtube.com/watch?v=G": Exception("not available in your country")}
        with self.assertRaises(SystemExit) as cm:
            watch.fetch("https://www.youtube.com/watch?v=G", None)
        self.assertTrue(str(cm.exception).startswith("DOWNLOAD_FAILED"))


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(OUT, ignore_errors=True)
        OUT.mkdir(parents=True)
        cls.video = OUT / "clip.mp4"
        make_video(cls.video)
        r = run_script(cls.video, "--out", OUT / "run", "--no-transcript")
        assert r.returncode == 0, r.stderr
        cls.report = pathlib.Path(r.stdout.strip().splitlines()[-1])

    def test_cuts_found(self):
        cuts = watch.cuts(self.video, 0.3)
        self.assertEqual(len(cuts), 3)
        for got, want in zip(cuts, [1, 2, 3]):
            self.assertAlmostEqual(got, want, delta=0.1)

    def test_report(self):
        text = self.report.read_text(encoding="utf-8")
        self.assertIn("3 cuts -> 4 shots", text)
        self.assertIn("LUFS", text)
        self.assertIn("language: skipped", text)

    def test_sheets_written(self):
        run = OUT / "run"
        self.assertTrue((run / "shots_1.jpg").exists())
        self.assertTrue((run / "timeline_1.jpg").exists())

    def test_bad_frame_is_skipped_not_reused(self):
        folder = OUT / "grab"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        stale = folder / "b00_0004.jpg"                              # left over from an "earlier run"
        shutil.copy(OUT / "run" / "shots_1.jpg", stale)
        got = watch.grab(self.video, [0.5, 1.5, 2.5, 99.0], 90, folder)
        self.assertEqual(sorted(got), [0.5, 1.5, 2.5])               # past the end: no frame
        self.assertFalse(stale.exists())
        empty = folder / "empty.jpg"
        empty.write_bytes(b"")                                       # an empty file must not crash
        self.assertIsNone(watch.load(empty, 90))

    def test_one_pass_picks_the_right_frames(self):
        got = watch.grab(self.video, [0.5, 1.5, 2.5, 3.5], 90, OUT / "grab2")
        colours = [watch.load(got[t], 90).getpixel((45, 80)) for t in (0.5, 1.5, 2.5, 3.5)]
        want = [(255, 0, 0), (0, 0, 255), (0, 128, 0), (255, 255, 255)]
        for c, w in zip(colours, want):
            self.assertTrue(all(abs(x - y) < 40 for x, y in zip(c, w)), (c, w))

    def test_video_facts(self):
        fx = watch.facts(self.video)
        self.assertEqual((fx["width"], fx["height"], fx["fps"]), (180, 320, 30.0))
        self.assertTrue(fx["has_audio"])
        self.assertEqual(fx["video_codec"], "h264")

    def test_report_json_hook_sheet_and_graph(self):
        run = OUT / "run"
        data = json.loads((run / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(data["summary"]["cuts"], 3)
        self.assertEqual(data["video"]["width"], 180)
        self.assertTrue((run / "hook_1.jpg").exists())
        self.assertTrue((run / "loudness.png").exists())
        text = (run / "report.md").read_text(encoding="utf-8")
        self.assertIn("## Video", text)
        self.assertIn("180x320, 30.0 fps", text)

    def test_compare_earlier_runs(self):
        r = run_script("--compare", OUT / "run", OUT / "run" / "report.json", "--out", OUT / "cmp")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = pathlib.Path(r.stdout.strip().splitlines()[-1]).read_text(encoding="utf-8")
        self.assertEqual(text.count("| 4.0 s |"), 2)

    def test_several_files_and_clean(self):
        second = OUT / "second.mp4"
        shutil.copy(self.video, second)
        r = run_script(self.video, second, "--out", OUT / "multi", "--no-transcript", "--no-ocr", "--clean", "--fresh")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertTrue(lines[-1].endswith(".md") and "compare_" in lines[-1])
        self.assertTrue(second.exists())                             # --clean never deletes the user's own file
        for rep in lines[:2]:
            self.assertFalse((pathlib.Path(rep).parent / "frames").exists())

    def test_reuses_an_earlier_analysis(self):
        clip = OUT / "again.mp4"
        shutil.copy(self.video, clip)
        first = run_script(clip, "--no-transcript", "--no-ocr")
        self.assertEqual(first.returncode, 0, first.stderr)
        report = pathlib.Path(first.stdout.strip().splitlines()[-1])
        stamp = report.stat().st_mtime
        again = run_script(clip, "--no-transcript", "--no-ocr")
        self.assertIn("reusing the earlier analysis", again.stderr)
        self.assertEqual(again.stdout.strip().splitlines()[-1], str(report))
        self.assertEqual(report.stat().st_mtime, stamp)                 # nothing was redone
        time.sleep(0.05)
        fresh = run_script(clip, "--no-transcript", "--no-ocr", "--fresh")
        self.assertNotIn("reusing", fresh.stderr)
        more = run_script(clip, "--no-transcript")                       # asks for OCR the first run skipped
        self.assertNotIn("reusing", more.stderr)

    def test_no_audio_track(self):
        silent = OUT / "silent.mp4"
        make_video(silent, audio=False)
        r = run_script(silent, "--out", OUT / "silent")             # transcript on: must skip, not crash
        self.assertEqual(r.returncode, 0, r.stderr)
        text = (OUT / "silent" / "report.md").read_text(encoding="utf-8")
        self.assertIn("language: no audio track", text)

    def test_unreadable_file(self):
        junk = OUT / "junk.mp4"
        junk.write_bytes(b"not a video")
        r = run_script(junk, "--out", OUT / "junk")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("BAD_VIDEO", r.stderr)


if __name__ == "__main__":
    unittest.main()
