"""Offline tests: build a tiny video with ffmpeg (3 hard cuts, a tone), run watch.py on it, check the report.
No network and no whisper model needed (--no-transcript)."""
import pathlib, shutil, subprocess, sys, unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "reel-watch" / "scripts" / "watch.py"
OUT = ROOT / "tests" / "_out"
sys.path.insert(0, str(SCRIPT.parent))
import watch  # noqa: E402

HAVE_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


def make_video(path):
    """4 s, 9:16, solid colour changes every second (3 cuts), 440 Hz tone"""
    colours = ["red", "blue", "green", "white"]
    inputs, chain = [], ""
    for i, c in enumerate(colours):
        inputs += ["-f", "lavfi", "-i", f"color=c={c}:s=180x320:d=1:r=30"]
        chain += f"[{i}:v]"
    inputs += ["-f", "lavfi", "-i", "sine=frequency=440:duration=4"]
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *inputs, "-filter_complex",
                    f"{chain}concat=n={len(colours)}:v=1:a=0[v]", "-map", "[v]", "-map", f"{len(colours)}:a",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True)


class Pure(unittest.TestCase):
    def test_mmss(self):
        self.assertEqual(watch.mmss(0), "0:00.0")
        self.assertEqual(watch.mmss(75.25), "1:15.2")


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg not installed")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree(OUT, ignore_errors=True)
        OUT.mkdir(parents=True)
        cls.video = OUT / "clip.mp4"
        make_video(cls.video)
        r = subprocess.run([sys.executable, str(SCRIPT), str(cls.video), "--out", str(OUT / "run"), "--no-transcript"],
                           capture_output=True, text=True)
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


if __name__ == "__main__":
    unittest.main()
