# -*- coding: utf-8 -*-
r"""音乐视频全自动管线 · 单文件 CLI（无需 AE、无需 GUI）

子命令：
  timeline  探测音频时长与人声入场点，排出歌词时间轴 -> work/<name>/timeline.json
  render    背景图 + 缓慢推镜 + 暗底 + 标题/歌词（drawtext）+ 混音 -> MP4
  check     ffprobe 校验 + 抽帧亮度/字幕检测 + 2x2 联系表
  run       上面三步串起来（可断点续跑，state.json）

用法：
  python mv.py run --job jobs/example.json
  python mv.py render --job jobs/example.json   # 单独重渲
  python mv.py check --job jobs/example.json

关键实现约束（都是踩过坑之后定下来的）：
  * ffmpeg 没有 fontconfig 配置时，drawtext 必须显式 fontfile=
  * 中文文本一律走 textfile=，不要把中文塞进 text= 里（转义地狱）
  * 滤镜参数里若用绝对路径，冒号要转义（如 <盘符>\:/fonts/msyh.ttc）；默认字体拷到工作目录用相对路径
  * 表达式里的逗号靠 ffmpeg 自己的单引号解析保护：alpha='if(lt(t,1),t,1)'
"""
import argparse
import re
import json
import os
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
# 工作目录刻意放在**无空格**的路径：ffmpeg 滤镜参数里带空格的路径会解析失败。
# 默认 ~/mvwork，可用 MV_WORK 覆盖。
WORK = os.environ.get("MV_WORK", os.path.join(os.path.expanduser("~"), "mvwork"))
FFMPEG = os.environ.get("MV_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("MV_FFPROBE", "ffprobe")

# 字体拷进工作目录，滤镜里只写相对路径：不出现冒号/空格，filtergraph 就不会解析炸
FONT_TITLE = "fonts/msyhbd.ttc"
FONT_BODY = "fonts/msyh.ttc"
# 默认用 Windows 自带的微软雅黑；其它系统用 MV_FONT_TITLE_SRC / MV_FONT_BODY_SRC
# 指到任意 TTF/TTC 即可。
_SYSROOT = os.environ.get("SystemRoot", "")
_FONT_DIR = os.path.join(_SYSROOT, "Fonts") if _SYSROOT else os.path.join(os.path.expanduser("~"), "fonts")
FONT_SRC = {"fonts/msyhbd.ttc": os.environ.get("MV_FONT_TITLE_SRC", os.path.join(_FONT_DIR, "msyhbd.ttc")),
            "fonts/msyh.ttc": os.environ.get("MV_FONT_BODY_SRC", os.path.join(_FONT_DIR, "msyh.ttc"))}


# ----------------------------------------------------------------------------- 工具
def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", **kw)


def probe(path):
    r = run([FFPROBE, "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", path])
    if r.returncode != 0:
        raise RuntimeError(f"ffprobe 失败: {path}\n{r.stderr[:400]}")
    try:
        info = json.loads(r.stdout)
    except ValueError as e:
        raise RuntimeError(f"ffprobe 返回非法 JSON: {path}: {e}") from None
    if not isinstance(info, dict):
        raise RuntimeError(f"ffprobe 返回结构异常: {path}")
    return info


def jobdir(job):
    d = os.path.join(WORK, "work", job["name"])
    os.makedirs(os.path.join(d, "texts"), exist_ok=True)
    for rel, src in FONT_SRC.items():
        dst = os.path.join(d, rel)
        if not os.path.exists(dst) and os.path.exists(src):
            import shutil
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
    return d


def load_job(path):
    with open(path, encoding="utf-8") as f:
        job = json.load(f)
    # audio / bg 写相对路径时：先按 job 文件所在目录找，再按仓库根目录找
    #（out 字段始终按仓库根目录解析）
    base = os.path.dirname(os.path.abspath(path))
    for k in ("audio", "bg"):
        v = job.get(k)
        if v and not os.path.isabs(v):
            cand = os.path.normpath(os.path.join(base, v))
            if not os.path.exists(cand):
                alt = os.path.normpath(os.path.join(ROOT, v))
                if os.path.exists(alt):
                    cand = alt
            job[k] = cand
    job.setdefault("width", 1920)
    job.setdefault("height", 1080)
    job.setdefault("fps", 30)
    job.setdefault("bitrate", "22M")
    job.setdefault("font_title", FONT_TITLE)
    job.setdefault("font_body", FONT_BODY)
    job.setdefault("lead_in", 5.0)
    job.setdefault("line_gap", 3.0)
    job.setdefault("line_dur", 6.0)
    job.setdefault("audio_filter", "loudnorm=I=-14:TP=-1.5:LRA=11")
    job.setdefault("out", os.path.join("out", f"{job.get('name', 'video')}.mp4"))
    validate_job(job)
    return job


def validate_job(job):
    for k in ("audio", "bg"):
        if not job.get(k):
            raise ValueError(f"job 缺少必填字段 {k}")
        if not os.path.isfile(job[k]):
            raise ValueError(f"job 的 {k} 文件不存在: {job[k]}")
    if not job.get("out"):
        raise ValueError("job 缺少 out 输出路径")
    lyrics = job.get("lyrics")
    if not isinstance(lyrics, list) or not lyrics:
        raise ValueError("job 的 lyrics 必须是非空列表")
    for k in ("width", "height", "fps"):
        v = job.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or v <= 0:
            raise ValueError(f"{k} 必须是正数")
    if job["lead_in"] < 0:
        raise ValueError("lead_in 不能为负")
    if job["line_dur"] <= 0:
        raise ValueError("line_dur 必须大于 0")
    if job["line_gap"] < 0:
        raise ValueError("line_gap 不能为负")
    for item in lyrics:
        if isinstance(item, dict):
            if item.get("dur") is not None and item["dur"] <= 0:
                raise ValueError("单句歌词 dur 必须大于 0")
            if item.get("start") is not None and item["start"] < 0:
                raise ValueError("单句歌词 start 不能为负")


def esc_path(p):
    """滤镜里的相对路径：正斜杠，不加引号、不转义冒号（cwd 已切到工作目录）。"""
    return p.replace("\\", "/").replace(":", "\\:")


# ----------------------------------------------------------------------------- timeline
def find_onset(audio, noise="-38dB", dur=0.3):
    """用 silencedetect 找第一段"非静音"的起点 = 人声/伴奏入场点。"""
    r = run([FFMPEG, "-hide_banner", "-nostats", "-i", audio,
             "-af", f"silencedetect=noise={noise}:d={dur}", "-f", "null", "-"])
    log = (r.stderr or "") + (r.stdout or "")
    return parse_silence(log)


def parse_silence(log):
    starts = [float(m) for m in re.findall(r"silence_start:\s*(-?[\d.]+)", log)]
    ends = [float(m) for m in re.findall(r"silence_end:\s*(-?[\d.]+)", log)]
    # 开头就静音 -> 第一段 silence 的 end 就是入场点；开头不静音 -> 0
    if starts and abs(starts[0]) < 0.05 and ends and ends[0] >= 0:
        return ends[0], {"silence_starts": starts, "silence_ends": ends}
    return 0.0, {"silence_starts": starts, "silence_ends": ends}


def cmd_timeline(job, force=False):
    d = jobdir(job)
    out = os.path.join(d, "timeline.json")
    info = probe(job["audio"])
    try:
        duration = float(info["format"]["duration"])
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(f"ffprobe 未返回有效音频时长: {e}") from None
    if duration <= 0:
        raise ValueError(f"音频时长必须为正: {duration}")
    onset, sil = find_onset(job["audio"])

    lines = job["lyrics"]
    start = onset + job["lead_in"]
    cursor = start
    tl = []
    for i, item in enumerate(lines):
        text = item["text"] if isinstance(item, dict) else str(item)
        dur = (item.get("dur") if isinstance(item, dict) else None) or job["line_dur"]
        st = (item.get("start") if isinstance(item, dict) else None)
        if st is None:
            st = cursor
        cursor = max(cursor, st) + dur + job["line_gap"]
        end = min(st + dur, duration - 0.2)
        if end <= st:
            raise ValueError(f"第 {i+1} 句歌词时间区间无效（start={st:.3f}, end={end:.3f}，音频长 {duration:.3f}s）")
        tl.append({"i": i + 1, "text": text, "start": round(st, 3),
                   "end": round(end, 3)})

    data = {
        "audio": os.path.abspath(job["audio"]),
        "duration": round(duration, 3),
        "onset": round(onset, 3),
        "silence": sil,
        "lines": tl,
        "generated": datetime.now().isoformat(timespec="seconds"),
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)

    # 每段文字落成 txt，给 drawtext textfile= 用（中文不进 filter 字符串）
    for i, e in enumerate(tl):
        with open(os.path.join(d, "texts", f"lyric_{i+1}.txt"), "w", encoding="utf-8") as f:
            f.write(e["text"])
    for key, name in (("title", "title"), ("subtitle", "subtitle"), ("footer", "footer")):
        if job.get(key):
            with open(os.path.join(d, "texts", f"{name}.txt"), "w", encoding="utf-8") as f:
                f.write(job[key])

    print(f"[timeline] 时长 {duration:.2f}s · 入场点 {onset:.3f}s · {len(tl)} 句")
    for e in tl:
        print(f"   {e['start']:6.2f} → {e['end']:6.2f}  {e['text']}")
    return data


# ----------------------------------------------------------------------------- render
def dt(relpath, font, size, color, y, start, end, fade=0.4, border=5, x="(w-text_w)/2"):
    """拼一个 drawtext。relpath 是相对工作目录的路径（如 texts/lyric_1.txt）。"""
    txt = esc_path(relpath)
    dur_span = max(end - start, 0.01)
    eff_fade = max(round(min(fade, dur_span * 0.4), 2), 0.01)
    alpha = (f"alpha='if(lt(t,{start + eff_fade:.2f}),(t-{start:.2f})/{eff_fade:.2f},"
             f"if(gt(t,{end - eff_fade:.2f}),({end:.2f}-t)/{eff_fade:.2f},1))'")
    en = f"enable='between(t,{start:.2f},{end:.2f})'"
    return (f"drawtext=fontfile={font}:textfile={txt}:fontsize={size}:fontcolor={color}"
            f":x={x}:y={y}:borderw={border}:bordercolor=black@0.65"
            f":{alpha}:{en}")


def make_overlay(d, W, H):
    """生成一张渐变压暗层（PNG，带 alpha）：底部压暗给歌词，顶部轻压给标题。
    用 PIL 一次生成、反复复用，比 drawbox 的硬边好看得多。"""
    path = os.path.join(d, "overlay.png")
    if os.path.exists(path):
        return "overlay.png"
    from PIL import Image
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    px = im.load()
    for y in range(H):
        r = y / (H - 1)
        if r > 0.35:                      # 底部：0 → 0.82 变暗（歌词区必须压住）
            a = int(255 * 0.82 * ((r - 0.35) / 0.65) ** 0.9)
        elif r < 0.22:                    # 顶部：0.30 → 0
            a = int(255 * 0.30 * (1 - r / 0.22))
        else:
            a = 0
        if a:
            for x in range(0, W):
                px[x, y] = (0, 0, 0, a)
    im.save(path)
    return "overlay.png"


def cmd_render(job, tl=None):
    d = jobdir(job)
    tl = tl or json.load(open(os.path.join(d, "timeline.json"), encoding="utf-8"))
    W, H, FPS = job["width"], job["height"], job["fps"]
    dur = min(tl["duration"], job.get("max_duration") or 1e9)
    out = job["out"] if os.path.isabs(job["out"]) else os.path.join(ROOT, job["out"])
    os.makedirs(os.path.dirname(out), exist_ok=True)
    ov = make_overlay(d, W, H)

    # 画面：封面推镜 -> 渐变压暗层 -> 标题/副标/歌词/页脚
    cover = (f"scale={int(W*1.25)}:-1:force_original_aspect_ratio=increase,"
             f"crop={W}:{H},"
             f"zoompan=z='min(zoom+0.00025,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
             f":d=1:s={W}x{H}:fps={FPS},"
             f"trim=duration={dur:.3f},setpts=PTS-STARTPTS")
    fades = f"fade=t=in:st=0:d=0.8,fade=t=out:st={max(dur-1.2,0):.2f}:d=1.2"

    chain = []          # 这里只放文字层，画在 overlay 之后
    t0 = tl["onset"]
    if job.get("title"):
        chain.append(dt("texts/title.txt", job["font_title"], 150,
                        "white", int(H * 0.26), t0 + 0.3, t0 + 7.0, fade=0.6, border=7,
                        x=int(W * 0.065)))
    if job.get("subtitle"):
        chain.append(dt("texts/subtitle.txt", job["font_body"], 48,
                        "0xE8F1FF", int(H * 0.44), t0 + 1.1, t0 + 7.0, fade=0.6, border=4,
                        x=int(W * 0.07)))
    for i, e in enumerate(tl["lines"]):
        chain.append(dt(f"texts/lyric_{i+1}.txt", job["font_body"],
                        84, "white", int(H * 0.80), e["start"], e["end"], fade=0.35, border=6))
    if job.get("footer"):
        chain.append(dt("texts/footer.txt", job["font_body"], 34,
                        "white@0.62", int(H * 0.935), 0.5, dur, fade=0.5, border=2))

    texts = ",".join(chain)
    fc = (f"[0:v]{cover},{fades}[b0];"
          f"[b0]format=rgba[b];"
          f"[b][1:v]overlay=0:0:format=auto[o];"
          f"[o]{texts},format=yuv420p[v]")
    af = job["audio_filter"]
    cmd = [FFMPEG, "-hide_banner", "-y", "-loglevel", "warning", "-stats",
           "-loop", "1", "-t", f"{dur:.3f}", "-i", job["bg"],
           "-loop", "1", "-t", f"{dur:.3f}", "-i", ov,
           "-i", job["audio"],
           "-filter_complex", fc,
           "-map", "[v]", "-map", "2:a",
           "-af", af, "-c:a", "aac", "-b:a", "320k", "-ar", "44100",
           "-c:v", "libx264", "-preset", "medium", "-b:v", job["bitrate"],
           "-maxrate", job["bitrate"], "-bufsize", job["bitrate"],
           "-pix_fmt", "yuv420p", "-r", str(FPS), "-shortest", out]

    t = time.time()
    r = run(cmd, cwd=d)
    cost = time.time() - t
    if r.returncode != 0:
        print(r.stderr[-2500:], file=sys.stderr)
        raise SystemExit("渲染失败")
    size = os.path.getsize(out) / 1e6
    real = cost / dur
    print(f"[render] {out}\n         耗时 {cost:.1f}s / 片长 {dur:.1f}s = {real:.2f}x 实时 · {size:.1f} MB")
    return {"out": out, "seconds": round(cost, 1), "size_mb": round(size, 2), "realtime_x": round(real, 2)}


# ----------------------------------------------------------------------------- check
def cmd_check(job, tl=None):
    d = jobdir(job)
    out = job["out"] if os.path.isabs(job["out"]) else os.path.join(ROOT, job["out"])
    if not os.path.isfile(out):
        raise RuntimeError(f"待检查的成片不存在: {out}")
    info = probe(out)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    dur = float(info["format"]["duration"])
    vbr = int(v.get("bit_rate") or 0) / 1e6

    # 采样点：优先取每句歌词的中点（这样才真的验证"字幕该出现时出现了"），
    # 再补一个片头和一个片尾，最多 6 个。
    tl = tl or json.load(open(os.path.join(d, "timeline.json"), encoding="utf-8"))
    marks = [("片头", min(2.0, dur * 0.05))]
    for e in tl["lines"]:
        if (e["start"] + e["end"]) / 2 < dur:
            marks.append((f"句{e['i']}", (e["start"] + e["end"]) / 2))
    marks.append(("片尾", max(dur - 1.5, 0)))
    marks = marks[:6]

    frames = {}
    for name, t in marks:
        p = os.path.join(d, f"frame_{name}.png")
        t = min(max(t, 0.0), max(dur - 0.05, 0.0))
        r = run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.2f}",
                 "-i", out, "-frames:v", "1", p])
        if r.returncode != 0 or not os.path.isfile(p):
            raise RuntimeError(f"抽帧失败 t={t:.2f}s: {(r.stderr or '')[:200]}")
        frames[name] = (t, p)

    result = {"duration": round(dur, 2), "w": v["width"], "h": v["height"],
              "fps": v["r_frame_rate"], "v_bitrate_mbps": round(vbr, 2),
              "size_mb": round(os.path.getsize(out) / 1e6, 2),
              "audio": (a or {}).get("codec_name"), "frames": {}, "checks": []}

    try:
        from PIL import Image
        for name, (t, p) in frames.items():
            im = Image.open(p).convert("L")
            px = list(im.getdata())
            mean = sum(px) / len(px)
            bottom = im.crop((0, int(im.height * 0.66), im.width, im.height))
            bpx = list(bottom.getdata())
            bright = sum(1 for x in bpx if x > 200) / len(bpx)
            result["frames"][f"{name}@{t:.1f}s"] = {"luma": round(mean, 1),
                                                    "bottom_bright_ratio": round(bright, 4)}
        # 判据
        ok_black = all(f["luma"] > 12 for f in result["frames"].values())
        lyric_frames = [f for k, f in result["frames"].items() if k.startswith("句")]
        ok_subs = bool(lyric_frames) and all(f["bottom_bright_ratio"] > 0.0015
                                             for f in lyric_frames)
        result["checks"].append(("黑帧/未渲染", ok_black))
        result["checks"].append((f"每句歌词在框内({len(lyric_frames)} 帧)", ok_subs))
        result["checks"].append((f"分辨率匹配 job({job['width']}x{job['height']})",
                                 v["width"] == job["width"] and v["height"] == job["height"]))
        # 静态封面走 ABR 会自然把码率压到 1~2 Mbps —— 这并不代表糊。
        # 判"糊不糊"要看锐度：对抽帧做拉普拉斯（FIND_EDGES）后的像素方差。
        from PIL import ImageFilter, ImageStat
        sharp = []
        for name, (t, p) in frames.items():
            g = Image.open(p).convert("L").filter(ImageFilter.FIND_EDGES)
            sharp.append(round(ImageStat.Stat(g).var[0], 1))
        result["sharpness"] = dict(zip([k for k in result["frames"]], sharp))
        med = sorted(sharp)[len(sharp) // 2]
        result["checks"].append((f"画面锐度(边缘方差中位 {med:.0f})", med > 60))
        if job.get("cbr"):
            result["checks"].append(("码率≈22Mbps(CBR)", 18 <= vbr <= 26))
        else:
            result["checks"].append((f"码率 {vbr:.2f}Mbps（ABR 参考值，不作判据）", True))
        result["checks"].append(("有音轨", bool(a)))
        # 联系表：最多 4 张 2x2
        sheet = os.path.join(d, "contact_sheet.png")
        picks = [p for _, p in list(frames.values())[:4]]
        while len(picks) < 4:
            picks.append(picks[-1])
        ims = [Image.open(p).resize((960, 540)) for p in picks]
        canvas = Image.new("RGB", (1920, 1080))
        canvas.paste(ims[0], (0, 0)); canvas.paste(ims[1], (960, 0))
        canvas.paste(ims[2], (0, 540)); canvas.paste(ims[3], (960, 540))
        canvas.save(sheet)
        result["contact_sheet"] = sheet
    except ImportError:
        result["checks"].append(("PIL 缺失，跳过像素检测", False))

    with open(os.path.join(d, "check.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1, default=str)

    print(f"[check] {result['duration']}s · {result['w']}x{result['h']} · "
          f"{result['fps']} · 视频 {result['v_bitrate_mbps']} Mbps · 音频 {result['audio']}")
    for name, ok in result["checks"]:
        print(f"   {'PASS' if ok else 'FAIL'}  {name}")
    if result.get("contact_sheet"):
        print(f"   联系表: {result['contact_sheet']}")
    return result


# ----------------------------------------------------------------------------- run
def cmd_run(job):
    d = jobdir(job)
    st = {"name": job["name"], "started": datetime.now().isoformat(timespec="seconds"), "steps": {}}
    state = os.path.join(d, "state.json")
    try:
        tl = cmd_timeline(job)
        st["steps"]["timeline"] = "ok"
        st["render"] = cmd_render(job, tl)
        st["steps"]["render"] = "ok"
        st["check"] = cmd_check(job, tl)
        st["steps"]["check"] = "ok"
        st["status"] = "done"
    except SystemExit as e:
        st["status"] = "failed"
        st["error"] = str(e)
    finally:
        with open(state, "w", encoding="utf-8") as f:
            json.dump(st, f, ensure_ascii=False, indent=1, default=str)
    print(f"[run] {st['status']} -> {state}")
    return 0 if st["status"] == "done" else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["timeline", "render", "check", "run"])
    ap.add_argument("--job", required=True)
    a = ap.parse_args()
    try:
        job = load_job(a.job)
        rc = {"timeline": lambda: 0 if cmd_timeline(job) else 1,
              "render": lambda: 0 if cmd_render(job) else 1,
              "check": lambda: 0 if cmd_check(job) else 1,
              "run": lambda: cmd_run(job)}[a.cmd]()
    except (ValueError, RuntimeError, KeyError) as e:
        raise SystemExit(f"错误: {e}")
    sys.exit(rc or 0)


if __name__ == "__main__":
    main()
