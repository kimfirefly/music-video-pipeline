# -*- coding: utf-8 -*-
"""混合渲染：AE 出视觉件（唱片），ffmpeg 出音频响应 + 文字 + 排版。

分工——
  * **AE 负责"画质/质感"**：把模板里的 `唱片封面` 合成长渲染成一段黑底循环（黑底 = 便于抠/混合）
  * **ffmpeg 负责"数据驱动"**：标题/歌词/进度/频谱全部由音频和 job.json 决定

用法：
  python hybrid.py --job jobs/example.json --vinyl C:/mvwork/ae/elems/vinyl.mp4 --out out/example-hybrid.mp4

准备工作（一次性）：
  aerender -project C:/mvwork/ae/tpl.aep -comp "唱片封面" -s 0 -e 119 -output C:/mvwork/ae/elems/vinyl.mp4
  （注意 -comp 名字带尾空格的那个是 Final Comp；`唱片封面` 本身没有尾空格）
"""
import argparse
import json
import os
import subprocess
import sys

FFMPEG = os.environ.get("MV_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("MV_FFPROBE", "ffprobe")
WORK = os.environ.get(
    "MV_WORK",
    r"C:\mvwork" if os.name == "nt" else os.path.join(os.path.expanduser("~"), "mvwork"),
)
FONT_TITLE, FONT_BODY = "fonts/msyhbd.ttc", "fonts/msyh.ttc"

# AE 渲出来的唱片在 1920x1080 里的位置（PIL 量的非黑包围盒；换模板要重新量）
DISC_CROP = "crop=392:392:409:266"


def probe_dur(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", path], capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def make_mask(path, size=392):
    """圆形 alpha 蒙版：白色圆 + 黑色底。"""
    from PIL import Image
    if os.path.exists(path):
        return path
    im = Image.new("L", (size, size), 0)
    from PIL import ImageDraw
    ImageDraw.Draw(im).ellipse((2, 2, size - 3, size - 3), fill=255)
    im.save(path)
    return path


def dt(rel, font, size, color, y, start, end, fade=0.4, border=5, x="(w-text_w)/2"):
    alpha = (f"alpha='if(lt(t,{start + fade:.2f}),(t-{start:.2f})/{fade},"
             f"if(gt(t,{end - fade:.2f}),({end:.2f}-t)/{fade},1))'")
    return (f"drawtext=fontfile={font}:textfile={rel}:fontsize={size}:fontcolor={color}"
            f":x={x}:y={y}:borderw={border}:bordercolor=black@0.7"
            f":{alpha}:enable='between(t,{start:.2f},{end:.2f})'")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--vinyl", required=True, help="AE 渲的黑底唱片循环（mp4）")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()

    job = json.load(open(a.job, encoding="utf-8"))
    name = job["name"]
    d = os.path.join(WORK, "work", name)
    tl = json.load(open(os.path.join(d, "timeline.json"), encoding="utf-8"))
    dur = tl["duration"]
    W, H, FPS = job["width"], job["height"], job["fps"]
    out = os.path.abspath(a.out or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "out", f"{name}-混合版.mp4"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    mask = make_mask(os.path.join(d, "disc_mask.png"))
    overlay = os.path.join(d, "overlay.png")   # mv.py 生成过就复用
    if not os.path.exists(overlay):
        overlay = None

    # 背景：封面放大 + 缓慢推镜 + 高斯模糊 + 压暗
    bg = (f"scale={int(W*1.14)}:-1:force_original_aspect_ratio=increase,crop={W}:{H},"
          f"zoompan=z='min(zoom+0.00018,1.08)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
          f":d=1:s={W}x{H}:fps={FPS},trim=duration={dur:.3f},setpts=PTS-STARTPTS,"
          f"gblur=sigma=5,eq=brightness=-0.05:saturation=1.06,"
          f"drawbox=x=0:y={int(H*0.79)}:w={W}:h=200:color=black@0.32:t=fill")

    # 唱片：裁出圆盘 -> 放大 -> 圆形 alpha
    vin = f"{DISC_CROP},scale=620:620,format=rgba,setpts=PTS-STARTPTS"

    # 频谱：直接用音频算（所以它一定是跟着这首歌唱的，不需要 AE 里的音乐层）
    spec = ("showwaves=s=1600x200:mode=cline:rate=30:colors=0xDFF3FF,"
            "format=rgba,colorchannelmixer=aa=1.0")

    texts = []
    t0 = tl["onset"]
    if job.get("title"):
        texts.append(dt("texts/title.txt", FONT_TITLE, 132, "white", int(H * 0.24),
                        t0 + 0.3, t0 + 7.0, fade=0.6, border=7, x=int(W * 0.06)))
    if job.get("subtitle"):
        texts.append(dt("texts/subtitle.txt", FONT_BODY, 46, "0xE8F1FF", int(H * 0.40),
                        t0 + 1.1, t0 + 7.0, fade=0.6, border=4, x=int(W * 0.065)))
    for i, e in enumerate(tl["lines"]):
        texts.append(dt(f"texts/lyric_{i+1}.txt", FONT_BODY, 80, "white", int(H * 0.66),
                        e["start"], e["end"], fade=0.35, border=6))
    if job.get("footer"):
        texts.append(dt("texts/footer.txt", FONT_BODY, 26, "white@0.55", 18,
                        0.5, dur, fade=0.5, border=2))

    av = 4 if overlay else 3     # 输入顺序：bg / vinyl / mask / [overlay] / audio
    ow = 3 if overlay else None
    fc = (
        f"[0:v]{bg}[bgv];"
        f"[1:v]{vin}[vv];"
        f"[2:v]format=gray,scale=620:620:flags=lanczos[mk];"   # alphamerge 要求两边同尺寸
        f"[vv][mk]alphamerge[vd];"
        f"[bgv][vd]overlay=x={W-430}:y=300[b1];"
        + (f"[b1][{ow}:v]overlay=0:0:format=auto[b2];" if overlay else "[b1]null[b2];")
        + f"[{av}:a]asplit=2[as][araw];[araw]"
        + job.get("audio_filter", "loudnorm=I=-14:TP=-1.5:LRA=11") + "[aout];"
        f"[as]{spec}[spv];"
        f"[b2][spv]overlay=x={int((W-1600)/2)}:y={int(H*0.79)}[b3];"
        f"[b3]{','.join(texts)},format=yuv420p[v]"
    )

    cmd = [FFMPEG, "-hide_banner", "-y", "-loglevel", "warning", "-stats",
           "-loop", "1", "-t", f"{dur:.3f}", "-i", job["bg"],
           "-stream_loop", "-1", "-t", f"{dur:.3f}", "-i", a.vinyl,
           "-loop", "1", "-t", f"{dur:.3f}", "-i", mask]
    if overlay:
        cmd += ["-loop", "1", "-t", f"{dur:.3f}", "-i", overlay]
    cmd += ["-i", job["audio"], "-filter_complex", fc,
            "-map", "[v]", "-map", "[aout]",
            "-c:a", "aac", "-b:a", "320k", "-ar", "44100",
            "-c:v", "libx264", "-preset", "medium", "-b:v", job.get("bitrate", "22M"),
            "-maxrate", job.get("bitrate", "22M"), "-bufsize", job.get("bitrate", "22M"),
            "-pix_fmt", "yuv420p", "-r", str(FPS), "-shortest", out]

    print("+ 输入顺序:", "bg / vinyl / mask" + (" / overlay" if overlay else "") + " / audio")
    r = subprocess.run(cmd, cwd=d, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if r.returncode != 0:
        print(r.stderr[-2500:], file=sys.stderr)
        sys.exit("混合渲染失败")
    print(f"[hybrid] {out}  {os.path.getsize(out)/1e6:.1f} MB  {probe_dur(out):.2f}s")


if __name__ == "__main__":
    main()
