from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from PIL import Image, ImageStat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_WAV = os.path.join(ROOT, "assets", "demo.wav")
DEMO_PNG = os.path.join(ROOT, "assets", "demo.png")


def _ffmpeg():
    return os.environ.get("MV_FFMPEG") or shutil.which("ffmpeg")


def _ffprobe():
    return os.environ.get("MV_FFPROBE") or shutil.which("ffprobe")


def _has_drawtext(ff):
    if not ff:
        return False
    try:
        r = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True,
                           encoding="utf-8", errors="replace", timeout=30)
        return "drawtext" in (r.stdout or "")
    except Exception:
        return False


FF = _ffmpeg()
FP = _ffprobe()
HAVE_FF = bool(FF and FP and _has_drawtext(FF))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_cli(cmd, env, timeout=120):
    r = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "mv.py")] + cmd,
                       cwd=ROOT, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r


def pick_font():
    env_t = os.environ.get("MV_FONT_TITLE_SRC")
    if env_t and os.path.isfile(env_t):
        return env_t
    candidates = [
        os.path.join(os.environ.get("SystemRoot", ""), "Fonts", "msyh.ttc"),
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    raise unittest.SkipTest("no usable font found; set MV_FONT_TITLE_SRC / MV_FONT_BODY_SRC")


@unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe with drawtext not available")
class TestFFmpegEndToEnd(unittest.TestCase):
    def test_fast_full_pipeline_and_frames(self):
        wav_hash_before = sha256(DEMO_WAV)
        png_hash_before = sha256(DEMO_PNG)
        tmp = tempfile.mkdtemp(prefix="mve2e_")
        self.addCleanup(shutil.rmtree, tmp, True)
        work = os.path.join(tmp, "mvwork")
        os.makedirs(work, exist_ok=True)
        font = pick_font()
        body_font = os.environ.get("MV_FONT_BODY_SRC") or font
        out_mp4 = os.path.join(tmp, "fast.mp4")
        job = {
            "name": "e2efast",
            "title": "Demo MV",
            "audio": DEMO_WAV,
            "bg": DEMO_PNG,
            "out": out_mp4,
            "lyrics": [{"text": "Hello MV"}, {"text": "你好世界"}],
            "lead_in": 0.2,
            "line_dur": 0.5,
            "line_gap": 0.2,
            "width": 640,
            "height": 360,
            "fps": 24,
            "bitrate": "4M",
        }
        jp = os.path.join(tmp, "job.json")
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False)
        env = dict(os.environ, MV_WORK=work, MV_FFMPEG=FF, MV_FFPROBE=FP,
                   MV_FONT_TITLE_SRC=font, MV_FONT_BODY_SRC=body_font,
                   PYTHONDONTWRITEBYTECODE="1")

        t0 = time.time()
        r = run_cli(["timeline", "--job", jp], env)
        self.assertEqual(r.returncode, 0, r.stderr)
        tl = json.loads(Path(os.path.join(work, "work", "e2efast", "timeline.json")).read_text(encoding="utf-8"))
        self.assertEqual(len(tl["lines"]), 2)
        exp_dur = min(tl["duration"], job.get("max_duration") or 1e9)

        r = run_cli(["render", "--job", jp], env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        render_elapsed = time.time() - t0
        self.assertTrue(os.path.isfile(out_mp4) and os.path.getsize(out_mp4) > 0)

        p = subprocess.run([FP, "-v", "error", "-print_format", "json",
                            "-show_format", "-show_streams", out_mp4],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        info = json.loads(p.stdout)
        vstream = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual((vstream["width"], vstream["height"]), (640, 360))
        real_dur = float(info["format"]["duration"])
        self.assertAlmostEqual(real_dur, exp_dur, delta=0.6)

        # check subcommand writes its report + contact sheet
        r = run_cli(["check", "--job", jp], env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        chk = json.loads(Path(os.path.join(work, "work", "e2efast", "check.json")).read_text(encoding="utf-8"))
        checks = dict(chk["checks"])
        self.assertTrue(checks["黑帧/未渲染"], chk["checks"])
        self.assertTrue(checks["每句歌词在框内(2 帧)"], chk["checks"])

        # extract 3 frames: pure background (t=0.05), lyric 1 midpoint, lyric 2 midpoint
        first_text_t = min(tl["lines"][0]["start"], tl["onset"] + 0.3)
        bg_t = min(first_text_t - 0.15, 0.9)
        self.assertGreater(bg_t, 0.8)
        times = [bg_t] + [(e["start"] + e["end"]) / 2.0 for e in tl["lines"]]
        imgs = []
        for i, t in enumerate(times):
            fpng = os.path.join(tmp, f"f{i}.png")
            q = subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y",
                                "-ss", f"{t:.3f}", "-i", out_mp4, "-frames:v", "1", fpng],
                               capture_output=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(q.returncode, 0, q.stderr)
            with Image.open(fpng) as _im:
                im = _im.convert("RGB")
            self.assertEqual(im.size, (640, 360))
            gray = im.convert("L")
            st = ImageStat.Stat(gray)
            self.assertGreater(st.stddev[0], 10.0)
            self.assertGreater(max(gray.getextrema()), 40)
            imgs.append(im)

        def diff_ratio(a, b):
            ga, gb = a.convert("L"), b.convert("L")
            pa, pb = list(ga.getdata()), list(gb.getdata())
            return sum(1 for x, y in zip(pa, pb) if abs(x - y) > 25) / len(pa)

        d_bg_1 = diff_ratio(imgs[0], imgs[1])
        d_bg_2 = diff_ratio(imgs[0], imgs[2])
        self.assertGreater(d_bg_1, 0.001, f"bg vs lyric1 diff too small: {d_bg_1}")
        self.assertGreater(d_bg_2, 0.001, f"bg vs lyric2 diff too small: {d_bg_2}")

        self.assertEqual(sha256(DEMO_WAV), wav_hash_before)
        self.assertEqual(sha256(DEMO_PNG), png_hash_before)
        print(f"\n[E2E] mp4={os.path.getsize(out_mp4)} bytes dur={real_dur:.3f}s "
              f"(timeline {exp_dur:.3f}s) render+timeline={render_elapsed:.2f}s "
              f"wh,h={(vstream['width'], vstream['height'])} "
              f"diff_bg_l1={d_bg_1:.4f} diff_bg_l2={d_bg_2:.4f}")

    def test_example_job_full_hd(self):
        # Full 1920x1080 render of jobs/example.json (real render, never skips on timeout).
        tmp = tempfile.mkdtemp(prefix="mvhq_")
        self.addCleanup(shutil.rmtree, tmp, True)
        work = os.path.join(tmp, "mvwork")
        font = pick_font()
        env = dict(os.environ, MV_WORK=work, MV_FFMPEG=FF, MV_FFPROBE=FP,
                   MV_FONT_TITLE_SRC=font, MV_FONT_BODY_SRC=os.environ.get("MV_FONT_BODY_SRC") or font,
                   PYTHONDONTWRITEBYTECODE="1")
        src_job = json.loads(Path(os.path.join(ROOT, "jobs", "example.json")).read_text(encoding="utf-8"))
        src_job["audio"] = DEMO_WAV
        src_job["bg"] = DEMO_PNG
        out_mp4 = os.path.join(tmp, "full.mp4")
        src_job["out"] = out_mp4
        jp = os.path.join(tmp, "job.json")
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(src_job, f, ensure_ascii=False)
        t0 = time.time()
        r = run_cli(["run", "--job", jp], env, timeout=180)
        cost = time.time() - t0
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        p = subprocess.run([FP, "-v", "error", "-print_format", "json",
                            "-show_format", "-show_streams", out_mp4],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        info = json.loads(p.stdout)
        v = next(s for s in info["streams"] if s["codec_type"] == "video")
        self.assertEqual((v["width"], v["height"]), (1920, 1080))
        print(f"\n[E2E-HD] full example dur={float(info['format']['duration']):.3f}s cost={cost:.2f}s")


if __name__ == "__main__":
    unittest.main()
