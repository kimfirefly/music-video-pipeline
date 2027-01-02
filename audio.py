# -*- coding: utf-8 -*-
"""音频两步：分离（UVR 模型）+ 换声（RVC）。

后端（audio-separator / rvc-python）装了就直接跑，没装就打印可直接复制的命令：
  * 有 RVC 整合包（图形界面）时，用 MV_RVC_BUNDLE 指到它的目录；
所以这里做成"命令生成器 + 可执行封装"：装了就直接跑，没装就打印**可直接复制**的命令。

用法：
  python audio.py stems --in "song.mp3" --out "<工作目录>/work/x/stems"
  python audio.py cover --in "<工作目录>/work/x/stems/vocals.wav" --model "rvc_models/xxx.pth"
  python audio.py info

⚠️ 路径与版本规矩：
  * RVC 的 faiss 不支持中文路径 -> 所有中间产物放纯 ASCII 目录（默认 ~/mvwork）
  * RVC 的 torch 建议 cu128 系：老版本 cu118 在部分显卡上跑声码器会整进程硬崩
"""
import argparse
import os
import shutil
import subprocess
import sys

PY = sys.executable
WORK = os.environ.get("MV_WORK", os.path.join(os.path.expanduser("~"), "mvwork"))
RVC_BUNDLE = os.environ.get("MV_RVC_BUNDLE", "")   # 可选：RVC 整合包目录


def which(name):
    return shutil.which(name)


def info():
    print(f"python        : {PY}")
    print(f"工作目录       : {WORK}")
    for mod in ("torch", "audio_separator", "rvc_python", "librosa"):
        try:
            __import__(mod)
            print(f"{mod:<14}: 已装")
        except Exception:
            print(f"{mod:<14}: 未装")
    print(f"audio-separator CLI: {which('audio-separator') or '不在 PATH'}")
    if RVC_BUNDLE:
        print(f"RVC 整合包     : {'存在' if os.path.isdir(RVC_BUNDLE) else '不存在'} {RVC_BUNDLE}")
    else:
        print("RVC 整合包     : 未设置（可用 MV_RVC_BUNDLE 指到整合包目录）")


def stems(a, ):
    out = a.out
    os.makedirs(out, exist_ok=True)
    cmd = [a.separator or "audio-separator", a.input,
           "--output_dir", out, "--output_format", "WAV",
           "-m", a.model]
    try:
        __import__("audio_separator")
    except Exception:
        print("!! 没装 audio-separator，先跑：\n")
        print('   pip install "audio-separator[gpu]"     # 或 [cpu]\n')
        print("装好之后这条命令等价于：\n")
        print("   " + subprocess.list2cmdline(cmd) + "\n")
        print(f"分离出来的 vocals 拿去换声；想分主唱/和声再跑一次 -m {a.karaoke_model}")
        return 2
    print("+ " + subprocess.list2cmdline(cmd))
    return subprocess.call(cmd)


def cover(a):
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or ".", exist_ok=True)
    cmd = [PY, "-m", "rvc_python", "cli",
           "-i", a.input, "-o", a.out, "-mp", a.model,
           "-de", a.device, "-me", a.method, "-pi", str(a.pitch),
           "-ir", str(a.index_rate), "-fr", str(a.filter_radius),
           "-rmr", str(a.rms_mix_rate), "-pr", str(a.protect)]
    if a.index:
        cmd += ["-ip", a.index]
    try:
        __import__("rvc_python")
    except Exception:
        print("!! 没装 rvc-python（或装在了别的解释器里）。推荐：\n")
        print("   py -3.10 -m venv venv-rvc && venv-rvc\\Scripts\\activate")
        print("   pip install rvc-python")
        print("   pip install torch torchaudio   # 按你的 CUDA 版本选 wheel")
        print("   # 建议 cu128 系：老版本 cu118 在部分显卡上跑声码器会整进程硬崩\n")
        print("等价命令：\n   " + subprocess.list2cmdline(cmd))
        if RVC_BUNDLE and os.path.isdir(RVC_BUNDLE):
            print(f"\n也可以走整合包（图形界面）：{RVC_BUNDLE}\\go-web.bat")
        return 2
    print("+ " + subprocess.list2cmdline(cmd))
    return subprocess.call(cmd)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info", help="看看这台机器上装了哪些后端")
    p.set_defaults(fn=lambda a: info() or 0)

    p = sub.add_parser("stems", help="分轨：人声 / 伴奏（UVR 的 BS-RoFormer）")
    p.add_argument("--in", dest="input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--model", default="model_bs_roformer_ep_317_sdr_12.9755.ckpt")
    p.add_argument("--karaoke-model", default="UVR_MDXNET_KARA_2.onnx",
                   help="主唱 vs 和声分离用的模型")
    p.add_argument("--separator", default=None, help="audio-separator 可执行文件路径")
    p.set_defaults(fn=stems)

    p = sub.add_parser("cover", help="换声：RVC 推理")
    p.add_argument("--in", dest="input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--model", required=True, help=".pth 模型路径")
    p.add_argument("--index", default=None, help=".index 特征文件（可选，能提质量）")
    p.add_argument("--device", default="cuda:0")
    p.add_argument("--method", default="rmvpe", choices=["rmvpe", "harvest", "crepe", "pm"])
    p.add_argument("--pitch", type=int, default=0)
    p.add_argument("--index-rate", type=float, default=0.75)
    p.add_argument("--filter-radius", type=int, default=3)
    p.add_argument("--rms-mix-rate", type=float, default=0.25)
    p.add_argument("--protect", type=float, default=0.33)
    p.set_defaults(fn=cover)

    a = ap.parse_args()
    sys.exit(a.fn(a) or 0)


if __name__ == "__main__":
    main()
