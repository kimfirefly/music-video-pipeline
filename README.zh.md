# 音乐视频管线（mv.py）

把"选曲 → 时间轴 → 渲染 → 自检"做成**一条命令**：`timeline → render → check`，中间用 `state.json` 断点续跑。

默认渲染器是纯 **ffmpeg**——不依赖 AE、不依赖 GUI、不依赖 GUI 授权。AE 只作为可选的高质量路线保留（见「混合渲染」）。

## 依赖

| 依赖 | 说明 |
|---|---|
| Python 3.9+ | 核心管线只用标准库 |
| ffmpeg（**必须带 `drawtext`**） | 需要 `libfreetype`；没有它的构建渲不出文字 |
| ffprobe | 与 ffmpeg 同发行版 |
| Pillow | 渐变压暗层与像素级自检（`pip install -r requirements.txt`） |

ffmpeg / ffprobe 不在 `PATH` 里时：

```bash
export MV_FFMPEG=/path/to/ffmpeg.exe
export MV_FFPROBE=/path/to/ffprobe.exe
```

## 快速开始

仓库自带一份**合成出来的示例素材**（demo.wav / demo.png），克隆下来就能跑：

```bash
python mv.py run --job jobs/example.json
```

产物：

- `out/demo.mp4`——成片
- `C:/mvwork/work/demo/`（非 Windows 为 `~/mvwork/work/demo/`）——`timeline.json`、`texts/*.txt`、
  `overlay.png`、抽帧、`contact_sheet.png`、`check.json`、`state.json`

拆开跑：

```bash
python mv.py timeline --job jobs/example.json   # 探时长与人声入场点，排歌词时间轴
python mv.py render   --job jobs/example.json   # 背景图 + 缓慢推镜 + 标题/歌词 + 混音 -> MP4
python mv.py check    --job jobs/example.json   # ffprobe + 抽帧 + 锐度 + 字幕检测
```

> 工作目录刻意放在**纯 ASCII、无空格**的路径：ffmpeg 滤镜参数里带空格或冒号的路径会解析失败。
> 用 `MV_WORK` 可以改。

## job 文件字段

```json
{
  "name": "demo",
  "title": "Demo Title",
  "subtitle": "music-video-pipeline example",
  "footer": "rendered by mv.py",
  "audio": "assets/demo.wav",
  "bg": "assets/demo.png",
  "lyrics": [
    { "text": "First line of the demo" },
    { "text": "Second line appears here" },
    { "text": "第三句中文也行" }
  ],
  "lead_in": 1.0,
  "line_dur": 3.0,
  "line_gap": 1.0,
  "width": 1920, "height": 1080, "fps": 30,
  "bitrate": "8M",
  "out": "out/demo.mp4"
}
```

| 字段 | 含义 |
|---|---|
| `name` | 工作目录名（`<MV_WORK>/work/<name>/`） |
| `title` / `subtitle` / `footer` | 可选文字块 |
| `audio` | 源音频；相对路径先按 job 文件所在目录找，再按仓库根目录找 |
| `bg` | 背景图（改成视频也行，要把 `cover` 那段滤镜换掉） |
| `lyrics` | `{text}` 或 `{text, start, dur}`；不给 `start` 就按 `lead_in/line_dur/line_gap` 排 |
| `lead_in` / `line_dur` / `line_gap` | 线性排版参数 |
| `max_duration` | 只渲前 N 秒（做小样用） |
| `cbr` | 强制 CBR 逼近目标码率（静态封面用不着） |
| `out` | 输出路径；相对路径按仓库根目录解析 |

## `check` 到底验了什么

不是"文件在不在"这种空检查。它用 ffprobe 探测成片，在**每句歌词的中点**抽帧（这样才真的验到"该出现的时候字幕在不在"），再加片头片尾，然后逐项判定：

- 没有黑帧/未渲染帧（逐帧平均亮度）
- 每句歌词在画面下三分之一产生了可见像素
- 分辨率是 1080p
- 锐度（抽帧做拉普拉斯后的像素方差）——静态封面走 ABR 时码率会被压得很低，但画面并不糊，只看码率会误判
- 有音轨
- 生成 2x2 联系表供人工复核

## 音频那一步（`audio.py`）

分轨（UVR）与换声（RVC）做成"**命令生成器 + 可执行封装**"：后端装了就直接跑，没装就打印可直接复制的命令。

```bash
python audio.py info
python audio.py stems --in song.wav --out C:/mvwork/work/x/stems
python audio.py cover --in stems/vocals.wav --out conv.wav --model rvc_models/xxx.pth
```

要点：分轨后端 `audio-separator`，换声后端 `rvc-python`；torch 的版本要跟你的 CUDA 对上（cu128 系更稳，
老 cu118 在部分显卡上跑声码器会整进程硬崩）；中间产物必须放纯 ASCII 路径，RVC 的 faiss 不吃非 ASCII 路径。

## 混合渲染（`hybrid.py`）

想要更好看的路线：让 AE 只出"质感件"（例如黑底唱片循环），ffmpeg 负责所有数据驱动的东西（标题、歌词、波形、混音）。

```bash
aerender -project C:/mvwork/ae/tpl.aep -comp "唱片封面" -s 0 -e 119 -output C:/mvwork/ae/elems/vinyl.mp4
python hybrid.py --job jobs/example.json --vinyl C:/mvwork/ae/elems/vinyl.mp4 --out out/example-hybrid.mp4
```

唱片在 1920x1080 画面里的位置写死在 `DISC_CROP`，换 AE 模板要重新量；蒙版与唱片必须同尺寸，否则
`alphamerge` 会让整条视频断流。

## 环境变量

| 变量 | 默认值 | 含义 |
|---|---|---|
| `MV_WORK` | `C:\mvwork`（Windows）/ `~/mvwork` | 临时工作目录；保持纯 ASCII 且无空格 |
| `MV_FFMPEG` | `ffmpeg` | ffmpeg 可执行文件 |
| `MV_FFPROBE` | `ffprobe` | ffprobe 可执行文件 |
| `MV_FONT_TITLE_SRC` | `C:\Windows\Fonts\msyhbd.ttc` | 标题字体（会拷进工作目录） |
| `MV_FONT_BODY_SRC` | `C:\Windows\Fonts\msyh.ttc` | 正文字体 |
| `MV_RVC_BUNDLE` | *(未设置)* | 可选：RVC 图形整合包目录 |

## 已知限制

1. **静态封面 + 缓慢推镜**，不是真·动态 MV；要用动态素材，把 `bg` 换成视频并把 `cover` 那段换成 `scale/crop`。
2. **歌词按句出现**，没有逐字卡拉OK；逐字要 ASS 的 `\kf`，走 `drawtext` 则要一个字一个滤镜。
3. **默认不做 AI 换声**，直接用原曲；需要的话自己跑 `audio.py cover`。
4. **偏 Windows**：默认字体是微软雅黑，且 `drawtext` 需要带 `libfreetype` 的 ffmpeg 构建；换平台用字体变量指到任意 TTF/TTC。

## 许可证

MIT