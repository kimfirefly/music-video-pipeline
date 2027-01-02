import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import mv  # noqa: E402

DEMO_WAV = os.path.join(ROOT, "assets", "demo.wav")
DEMO_PNG = os.path.join(ROOT, "assets", "demo.png")


class BaseTempTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="mvut_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.work = os.path.join(self.tmp, "workroot")
        os.makedirs(self.work, exist_ok=True)
        self._old_work = mv.WORK
        mv.WORK = self.work
        self.addCleanup(self._restore_work)

    def _restore_work(self):
        mv.WORK = self._old_work

    def make_job_dict(self, **over):
        audio = os.path.join(self.tmp, "a.wav")
        bg = os.path.join(self.tmp, "b.png")
        if not os.path.exists(audio):
            shutil.copy2(DEMO_WAV, audio)
        if not os.path.exists(bg):
            shutil.copy2(DEMO_PNG, bg)
        job = {
            "name": "unit",
            "audio": audio,
            "bg": bg,
            "out": os.path.join(self.tmp, "out.mp4"),
            "lyrics": ["第一句歌词", {"text": "second line"}],
            "lead_in": 1.0,
            "line_dur": 2.0,
            "line_gap": 0.5,
            "width": 640,
            "height": 360,
            "fps": 24,
        }
        job.update(over)
        return job

    def write_job(self, job):
        p = os.path.join(self.tmp, "job.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(job, f, ensure_ascii=False)
        return p


class TestJobValidation(BaseTempTest):
    def test_defaults_and_relative_resolution(self):
        job_dir = os.path.join(self.tmp, "jobs")
        os.makedirs(job_dir)
        shutil.copy2(DEMO_WAV, os.path.join(job_dir, "a.wav"))
        shutil.copy2(DEMO_PNG, os.path.join(job_dir, "b.png"))
        raw = {"name": "rel", "audio": "a.wav", "bg": "b.png", "lyrics": ["hi"]}
        p = os.path.join(job_dir, "job.json")
        with open(p, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        loaded = mv.load_job(p)
        self.assertEqual(loaded["audio"], os.path.join(job_dir, "a.wav"))
        self.assertEqual(loaded["bg"], os.path.join(job_dir, "b.png"))
        self.assertEqual(loaded["width"], 1920)
        self.assertEqual(loaded["fps"], 30)
        self.assertTrue(loaded["out"])

    def test_missing_audio_or_bg_field(self):
        j = self.make_job_dict()
        del j["audio"]
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(j))
        j2 = self.make_job_dict(bg="")
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(j2))

    def test_missing_media_files_raise_valueerror(self):
        j = self.make_job_dict(audio=os.path.join(self.tmp, "nope.wav"))
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(j))
        j = self.make_job_dict(bg=os.path.join(self.tmp, "nope.png"))
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(j))

    def test_empty_lyrics_rejected(self):
        for lyrics in ([], None, "not-a-list"):
            with self.assertRaises(ValueError):
                mv.load_job(self.write_job(self.make_job_dict(lyrics=lyrics)))

    def test_negative_lead_in_and_line_gap(self):
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(self.make_job_dict(lead_in=-0.1)))
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(self.make_job_dict(line_gap=-1)))

    def test_zero_line_dur_and_zero_fps(self):
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(self.make_job_dict(line_dur=0)))
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(self.make_job_dict(fps=0)))
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(self.make_job_dict(width=-640)))

    def test_negative_per_line_dur_rejected(self):
        j = self.make_job_dict(lyrics=[{"text": "x", "dur": -2}])
        with self.assertRaises(ValueError):
            mv.load_job(self.write_job(j))


class TestCli(BaseTempTest):
    def test_help_exit_zero(self):
        r = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "mv.py"), "--help"],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(r.returncode, 0)

    def test_invalid_job_cli_exits_nonzero_without_traceback(self):
        p = self.write_job(self.make_job_dict(lyrics=[]))
        env = dict(os.environ, MV_WORK=self.work, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-B", os.path.join(ROOT, "mv.py"), "timeline", "--job", p],
                           capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stderr)

    def test_env_isolation_subprocess(self):
        fake_ff = os.path.join(self.tmp, "custom-ffmpeg")
        fake_fp = os.path.join(self.tmp, "custom-ffprobe")
        env = dict(os.environ, MV_WORK=self.work, MV_FFMPEG=fake_ff, MV_FFPROBE=fake_fp,
                   PYTHONDONTWRITEBYTECODE="1")
        code = "import mv; print(mv.WORK); print(mv.FFMPEG); print(mv.FFPROBE)"
        r = subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT,
                           capture_output=True, encoding="utf-8", errors="replace", env=env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.strip().splitlines()
        self.assertEqual(lines, [self.work, fake_ff, fake_fp])
        self.assertFalse(os.path.exists(os.path.join(ROOT, "out")))


class TestTimeline(BaseTempTest):
    def test_exact_cues_and_utf8_no_bom_textfiles(self):
        j = mv.load_job(self.write_job(self.make_job_dict(
            title="标题", subtitle="sub", footer="foot",
            lyrics=["第一句", "English line", {"text": "自定义时长", "dur": 1.0}])))
        with mock.patch.object(mv, "probe", return_value={"format": {"duration": "15.0"}}), \
             mock.patch.object(mv, "find_onset", return_value=(1.5, {"silence_starts": [0.0], "silence_ends": [1.5]})):
            tl = mv.cmd_timeline(j)
        self.assertEqual(tl["onset"], 1.5)
        starts = [e["start"] for e in tl["lines"]]
        ends = [e["end"] for e in tl["lines"]]
        self.assertEqual(starts, [2.5, 5.0, 7.5])
        self.assertEqual(ends, [4.5, 7.0, 8.5])
        self.assertTrue(all(a < b for a, b in zip(starts, starts[1:])))
        d = os.path.join(self.work, "work", "unit")
        for i, txt in enumerate(["第一句", "English line", "自定义时长"], 1):
            with open(os.path.join(d, "texts", f"lyric_{i}.txt"), "rb") as _f:
                raw = _f.read()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"))
            self.assertEqual(raw.decode("utf-8"), txt)
        with open(os.path.join(d, "texts", "title.txt"), encoding="utf-8") as _tf:
            self.assertEqual(_tf.read(), "标题")

    def test_clamp_to_duration_and_overflow_rejected(self):
        j = mv.load_job(self.write_job(self.make_job_dict(
            lyrics=[{"text": "tail", "start": 13.0, "dur": 5.0}])))
        with mock.patch.object(mv, "probe", return_value={"format": {"duration": "15.0"}}), \
             mock.patch.object(mv, "find_onset", return_value=(0.0, {})):
            tl = mv.cmd_timeline(j)
        self.assertEqual(tl["lines"][0]["end"], 14.8)
        j2 = mv.load_job(self.write_job(self.make_job_dict(
            lyrics=[{"text": "too late", "start": 20.0}]), ))
        j2_path = self.write_job(self.make_job_dict(lyrics=[{"text": "too late", "start": 20.0}]))
        j2 = mv.load_job(j2_path)
        with mock.patch.object(mv, "probe", return_value={"format": {"duration": "15.0"}}), \
             mock.patch.object(mv, "find_onset", return_value=(0.0, {})):
            with self.assertRaises(ValueError):
                mv.cmd_timeline(j2)

    def test_probe_duration_invalid_or_nonpositive(self):
        j = mv.load_job(self.write_job(self.make_job_dict()))
        with mock.patch.object(mv, "probe", return_value={"format": {}}):
            with self.assertRaises(ValueError):
                mv.cmd_timeline(j)
        with mock.patch.object(mv, "probe", return_value={"format": {"duration": "0"}}):
            with self.assertRaises(ValueError):
                mv.cmd_timeline(j)


class TestSilenceAndProbe(BaseTempTest):
    def test_parse_silence_standard_and_negative_offset(self):
        onset, info = mv.parse_silence("silence_start: 0\nsilence_end: 1.25 | silence_duration: 1.25")
        self.assertEqual(onset, 1.25)
        self.assertEqual(info["silence_starts"], [0.0])
        onset, _ = mv.parse_silence("silence_start: -0.02\nsilence_end: 0.8")
        self.assertEqual(onset, 0.8)
        onset, _ = mv.parse_silence("silence_start: 0.0\nsilence_end: -0.5")
        self.assertEqual(onset, 0.0)

    def test_parse_silence_no_silence_or_non_initial_silence_fallback(self):
        onset, info = mv.parse_silence("frame= 100 fps=30")
        self.assertEqual(onset, 0.0)
        self.assertEqual(info["silence_starts"], [])
        onset, _ = mv.parse_silence("silence_start: 4.0\nsilence_end: 5.0")
        self.assertEqual(onset, 0.0)

    def test_find_onset_reads_stderr_and_stdout(self):
        fake = subprocess.CompletedProcess(args=[], returncode=0, stdout="",
                                           stderr="[af] silence_start: -0.01\n[af] silence_end: 0.9\n")
        with mock.patch.object(mv, "run", return_value=fake) as m:
            onset, _ = mv.find_onset("a.wav")
        self.assertEqual(onset, 0.9)
        self.assertIn("silencedetect=", " ".join(m.call_args[0][0]))

    def test_probe_nonzero_returncode(self):
        fake = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="boom")
        with mock.patch.object(mv, "run", return_value=fake):
            with self.assertRaises(RuntimeError):
                mv.probe("x.mp4")

    def test_probe_bad_json_and_valid_json(self):
        with mock.patch.object(mv, "run", return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout="{broken", stderr="")):
            with self.assertRaises(RuntimeError):
                mv.probe("x.mp4")
        payload = {"format": {"duration": "3.2"}, "streams": []}
        with mock.patch.object(mv, "run", return_value=subprocess.CompletedProcess(
                args=[], returncode=0, stdout=json.dumps(payload), stderr="")):
            self.assertEqual(mv.probe("x.mp4"), payload)


class TestFiltersAndRender(BaseTempTest):
    def test_esc_path_and_dt_quoting(self):
        p = "sub\\fonts" + chr(58) + "/msyh.ttc"
        self.assertEqual(mv.esc_path(p), "sub/fonts" + chr(92) + ":" + "/msyh.ttc")
        self.assertEqual(mv.esc_path("fonts/msyh.ttc"), "fonts/msyh.ttc")
        s = mv.dt("texts/lyric_1.txt", "fonts/msyh.ttc", 84, "white", 100, 1.0, 3.0)
        self.assertIn("fontfile=fonts/msyh.ttc", s)
        self.assertIn("textfile=texts/lyric_1.txt", s)
        self.assertIn("alpha='if(lt(t,1.40)", s)
        self.assertIn("enable='between(t,1.00,3.00)'", s)

    def test_dt_short_line_fade_clamped_and_normal_unchanged(self):
        s_short = mv.dt("texts/lyric_1.txt", "fonts/msyh.ttc", 84, "white", 288, 1.0, 1.5, fade=0.35)
        self.assertIn("between(t,1.00,1.50)", s_short)
        self.assertIn("lt(t,1.20)", s_short)
        self.assertIn("gt(t,1.30)", s_short)
        s_norm = mv.dt("texts/lyric_1.txt", "fonts/msyh.ttc", 84, "white", 288, 1.0, 4.0, fade=0.35)
        self.assertIn("alpha='if(lt(t,1.35),(t-1.00)/0.35,if(gt(t,3.65),(4.00-t)/0.35,1))'", s_norm)

    def test_render_command_structure_and_failure(self):
        j = mv.load_job(self.write_job(self.make_job_dict(
            title="T", subtitle="S", footer="F")))
        d = mv.jobdir(j)
        tl = {"duration": 15.0, "onset": 0.5,
              "lines": [{"i": 1, "text": "a", "start": 0.5, "end": 2.0},
                        {"i": 2, "text": "b", "start": 2.5, "end": 4.0}]}
        with open(os.path.join(d, "timeline.json"), "w", encoding="utf-8") as f:
            json.dump(tl, f)
        calls = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw))
            with open(j["out"], "wb") as out:
                out.write(b"fake")
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

        with mock.patch.object(mv, "run", side_effect=fake_run):
            res = mv.cmd_render(j, tl)
        self.assertEqual(res["out"], j["out"])
        cmd, kw = calls[0]
        self.assertEqual(kw.get("cwd"), d)
        fc = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("fontfile=fonts/msyh.ttc", fc)
        self.assertIn("textfile=texts/lyric_2.txt", fc)
        self.assertIn("alpha='if(lt(t,", fc)
        for flag in ("-pix_fmt", "-c:v", "-c:a"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("-pix_fmt") + 1], "yuv420p")
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")

        with mock.patch.object(mv, "run", return_value=subprocess.CompletedProcess(
                args=[], returncode=1, stdout="", stderr="encode fail")):
            with self.assertRaises(SystemExit):
                mv.cmd_render(j, tl)


class TestCheckLogic(BaseTempTest):
    def _fake_probe(self):
        return {
            "format": {"duration": "6.0"},
            "streams": [
                {"codec_type": "video", "width": 640, "height": 360, "r_frame_rate": "24/1", "bit_rate": "1500000"},
                {"codec_type": "audio", "codec_name": "aac"},
            ],
        }

    def _run_check_with_frames(self, mode):
        j = mv.load_job(self.write_job(self.make_job_dict(lyrics=[{"text": "hi", "start": 1.0, "dur": 2.0}])))
        tl = {"duration": 6.0, "onset": 0.0, "lines": [{"i": 1, "text": "hi", "start": 1.0, "end": 3.0}]}
        rng = random.Random(7)

        with open(j["out"], "wb") as out:
            out.write(b"placeholder")

        def fake_run(cmd, **kw):
            if "-frames:v" in cmd:
                p = cmd[-1]
                im = Image.new("RGB", (640, 360))
                px = im.load()
                for y in range(360):
                    for x in range(640):
                        if mode == "black":
                            v = 0
                        elif mode == "no_subtitle":
                            v = 90 if y < 240 else 40
                        else:
                            v = rng.randint(20, 140) if y < 235 else rng.randint(30, 110)
                        px[x, y] = (v, v, v)
                if mode == "content":
                    # draw bright lyric strokes in the lower third
                    for y in range(285, 305):
                        for x in range(120, 520, 3):
                            for dx in range(2):
                                px[x + dx, y] = (255, 255, 255)
                im.save(p)
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

        with mock.patch.object(mv, "probe", return_value=self._fake_probe()), \
             mock.patch.object(mv, "run", side_effect=fake_run):
            return mv.cmd_check(j, tl)

    def test_check_passes_content_and_flags_black(self):
        res = self._run_check_with_frames("content")
        checks = dict(res["checks"])
        self.assertTrue(checks["黑帧/未渲染"])
        self.assertTrue(checks["每句歌词在框内(1 帧)"])
        self.assertTrue(checks["有音轨"])
        self.assertTrue(os.path.isfile(res["contact_sheet"]))
        d = os.path.dirname(res["contact_sheet"])
        self.assertTrue(os.path.isfile(os.path.join(d, "check.json")))

        black = self._run_check_with_frames("black")
        self.assertFalse(dict(black["checks"])["黑帧/未渲染"])

    def test_check_flags_missing_subtitle_and_clamps_marks(self):
        res = self._run_check_with_frames("no_subtitle")
        self.assertFalse(dict(res["checks"])["每句歌词在框内(1 帧)"])
        j = mv.load_job(self.write_job(self.make_job_dict(
            lyrics=[{"text": "late", "start": 0.0, "dur": 5.9}])))
        tl = {"duration": 6.0, "onset": 0.0, "lines": [{"i": 1, "text": "late", "start": 5.9, "end": 5.98}]}
        seen_ss = []

        def fake_run(cmd, **kw):
            if "-frames:v" in cmd:
                seen_ss.append(float(cmd[cmd.index("-ss") + 1]))
                Image.new("RGB", (640, 360), (50, 50, 50)).save(cmd[-1])
            return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

        with open(j["out"], "wb") as out:
            out.write(b"placeholder")
        with mock.patch.object(mv, "probe", return_value=self._fake_probe()), \
             mock.patch.object(mv, "run", side_effect=fake_run):
            mv.cmd_check(j, tl)
        self.assertTrue(all(0 <= t <= 5.95 for t in seen_ss))

    def test_check_raises_when_frame_extraction_fails(self):
        j = mv.load_job(self.write_job(self.make_job_dict()))
        tl = {"duration": 6.0, "onset": 0.0, "lines": [{"i": 1, "text": "hi", "start": 1.0, "end": 2.0}]}
        with mock.patch.object(mv, "probe", return_value=self._fake_probe()), \
             mock.patch.object(mv, "run", return_value=subprocess.CompletedProcess(
                 args=[], returncode=1, stdout="", stderr="seek failed")):
            with self.assertRaises(RuntimeError):
                mv.cmd_check(j, tl)


if __name__ == "__main__":
    unittest.main()
