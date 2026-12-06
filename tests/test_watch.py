"""Offline tests: build a tiny video with ffmpeg (3 hard cuts, a tone), run watch.py on it, check the report.
No network and no whisper model needed (--no-transcript)."""
import pathlib, shutil, subprocess, sys, types, unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "reel-watch" / "scripts" / "watch.py"
OUT = ROOT / "tests" / "_out"
sys.path.insert(0, str(SCRIPT.parent))
import watch  # noqa: E402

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


def run_script(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)], capture_output=True, text=True)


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
        return {"requested_downloads": [{"filepath": str(dest)}]}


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
        _, _, out1, _ = watch.fetch("https://youtu.be/AAA", None)
        _, _, out2, _ = watch.fetch("https://x.com/u/status/123", None)
        self.assertNotEqual(out1, out2)
        self.assertEqual((out1 / "marker.txt").read_text(), "AAA")
        self.assertEqual((out2 / "marker.txt").read_text(), "123")

    def test_carousel_picks_one_video_and_keeps_stats(self):
        FakeYDL.INFO = {"https://www.instagram.com/p/CAR/": {
            "_type": "playlist", "id": "CAR", "like_count": 42, "description": "cap",
            "entries": [{"id": "img", "vcodec": "none"}, {"id": "v1"}, {"id": "v2"}]}}
        video, meta, out, note = watch.fetch("https://www.instagram.com/p/CAR/", None, item=2)
        self.assertEqual((out / "marker.txt").read_text(), "v2")
        self.assertEqual(meta["like_count"], 42)
        self.assertIn("2 videos", note)
        self.assertTrue(video.is_file())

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
        stale = OUT / "stale.png"
        shutil.copy(OUT / "run" / "shots_1.jpg", stale)
        self.assertIsNone(watch.frame(self.video, 99.0, stale))     # past the end: no frame
        self.assertFalse(stale.exists())
        stale.write_bytes(b"")                                       # an empty file must not crash
        with mock.patch.object(watch, "sh", return_value=subprocess.CompletedProcess([], 0, "", "")):
            self.assertIsNone(watch.frame(self.video, 1.0, stale))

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
