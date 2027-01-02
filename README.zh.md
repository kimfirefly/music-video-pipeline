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
- `~/mvwork/work/demo/`（可用 `MV_WORK` 覆盖）——`timeline.json`、`texts/*.txt`、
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
- 输出分辨率与 job 的 `width` x `height` 一致
- 锐度（抽帧做拉普拉斯后的像素方差）——静态封面走 ABR 时码率会被压得很低，但画面并不糊，只看码率会误判
- 有音轨
- 生成 2x2 联系表供人工复核

## 音频那一步（`audio.py`）

分轨（UVR）与换声（RVC）做成"**命令生成器 + 可执行封装**"：后端装了就直接跑，没装就打印可直接复制的命令。

```bash
python audio.py info
python audio.py stems --in song.wav --out ~/mvwork/work/x/stems
python audio.py cover --in stems/vocals.wav --out conv.wav --model rvc_models/xxx.pth
```

要点：分轨后端 `audio-separator`，换声后端 `rvc-python`；torch 的版本要跟你的 CUDA 对上（cu128 系更稳，
老 cu118 在部分显卡上跑声码器会整进程硬崩）；中间产物必须放纯 ASCII 路径，RVC 的 faiss 不吃非 ASCII 路径。

## 混合渲染（`hybrid.py`）

想要更好看的路线：让 AE 只出"质感件"（例如黑底唱片循环），ffmpeg 负责所有数据驱动的东西（标题、歌词、波形、混音）。

```bash
aerender -project <工作目录>/ae/tpl.aep -comp "唱片封面" -s 0 -e 119 -output <工作目录>/ae/elems/vinyl.mp4
python hybrid.py --job jobs/example.json --vinyl <工作目录>/ae/elems/vinyl.mp4 --out out/example-hybrid.mp4
```

唱片在 1920x1080 画面里的位置写死在 `DISC_CROP`，换 AE 模板要重新量；蒙版与唱片必须同尺寸，否则
`alphamerge` 会让整条视频断流。

## 环境变量

| 变量 | 默认值 | 含义 |
|---|---|---|
| `MV_WORK` | `~/mvwork` | 临时工作目录；保持纯 ASCII 且无空格 |
| `MV_FFMPEG` | `ffmpeg` | ffmpeg 可执行文件 |
| `MV_FFPROBE` | `ffprobe` | ffprobe 可执行文件 |
| `MV_FONT_TITLE_SRC` | `SystemRoot/Fonts/msyhbd.ttc`（无 `SystemRoot` 时为 `~/fonts/msyhbd.ttc`） | 标题字体（会拷进工作目录） |
| `MV_FONT_BODY_SRC` | `SystemRoot/Fonts/msyh.ttc`（无 `SystemRoot` 时为 `~/fonts/msyh.ttc`） | 正文字体 |
| `MV_RVC_BUNDLE` | *(未设置)* | 可选：RVC 图形整合包目录 |

## 已知限制

1. **静态封面 + 缓慢推镜**，不是真·动态 MV；要用动态素材，把 `bg` 换成视频并把 `cover` 那段换成 `scale/crop`。
2. **歌词按句出现**，没有逐字卡拉OK；逐字要 ASS 的 `\kf`，走 `drawtext` 则要一个字一个滤镜。
3. **默认不做 AI 换声**，直接用原曲；需要的话自己跑 `audio.py cover`。
4. **偏 Windows**：默认字体是微软雅黑，且 `drawtext` 需要带 `libfreetype` 的 ffmpeg 构建；换平台用字体变量指到任意 TTF/TTC。

## 测试

离线单测（不需要 ffmpeg，只在临时目录读写）：

```bash
python -B -m unittest discover -s tests -v
```

真实 ffmpeg/ffprobe 端到端集成测试（放在 `integration_tests/`，默认 discover `tests/` 不会跑到；
缺带 `drawtext` 的 ffmpeg 或 ffprobe 时自动跳过）：

```bash
export MV_FFMPEG=/path/to/ffmpeg
export MV_FFPROBE=/path/to/ffprobe
export MV_WORK=/tmp/mvwork          # 纯 ASCII、无空格路径
export MV_FONT_TITLE_SRC=/path/to/font.ttf   # 可选；中文歌词建议用支持中文的字体
export MV_FONT_BODY_SRC=/path/to/font.ttf
python -B -m unittest discover -s integration_tests -v
```

集成测试断言内容：640x360、24fps 短 job（含英文与中文歌词）跑完整 `timeline` -> `render` -> `check`；
mp4 存在；ffprobe 实测时长与 timeline 时长误差在 0.6s 内；在 3 个时间点（0.8 秒开场淡入之后、首句字幕之前的
纯背景时刻，以及两句歌词中点）抽帧，断言尺寸正确、非纯黑/纯白，且不同时间点帧间存在像素差异（证明字幕真的
随时间渲染）；`assets/demo.wav` 与 `assets/demo.png` 的 SHA-256 前后不变。场景 2 用 `run` 渲染仓库自带
`jobs/example.json`（1920x1080，超时上限 180s），超时直接报错而不跳过。

### 测试口径与实测状态

- **离线单测（已实测通过）**：24 个用例（`python -B -m unittest discover -s tests -v`，实测 `Ran 24 tests`、
  `OK`、0 skipped），覆盖时间轴精确计算（含自定义单句 `dur` 时按游标累加不重叠）、非法 job 校验
  （缺/不存在 `audio`/`bg`、空 `lyrics`、负 `lead_in`/`line_gap`、零 `line_dur`/`fps`）、
  `silencedetect` 解析、`ffprobe` 非零退出码与坏 JSON、`drawtext` 滤镜路径转义与参数引号保护
  （含极短句淡入淡出时长自适应缩放钳制——保证短于 2 倍 fade 的句子中段仍达到满亮度）、
  `cmd_render` 命令构建、`check` 对合成内容帧/黑帧/无字幕帧的分辨，以及 CLI 环境变量与子进程 UTF-8 显式解码隔离。
- **真实 ffmpeg 集成测试（已在本机实跑通过）**：2 个用例（实测 `Ran 2 tests`、`OK`、0 skipped），环境为
  Windows + 含 `libx264`/`drawtext`（libfreetype）的 FFmpeg N-92722 构建与 ffprobe，产物全部写入临时目录并自动清理：
  - 640x360、24fps 短句小样（英文+中文共 2 句极短歌词）：真实渲染出 771,117 字节 mp4，ffprobe 实测片长
    `15.958s`（timeline 预期 `15.900s`，在 0.6s 容差内）；`check` 的「黑帧/未渲染」与「每句歌词在框内(2 帧)」均 PASS；
    3 个抽帧亮度标准差均 >10，两句歌词中点帧相对纯背景帧的差异像素比例分别为 `0.1161` 与 `0.1910`（阈值 >0.001）；
    `demo.wav`/`demo.png` 前后 SHA-256 完全一致。
  - 完整 1920x1080 `jobs/example.json` 走 `run`（timeline → render → check）全流程：两次独立实跑均完整出片，
    ffprobe 片长 `15.900s`、分辨率 `1920x1080` 核对通过；两次实测耗时分别为 `20.53s` 与 `89.94s`（同机不同时刻实测波动）。
- **边界说明**：仅在 Windows + 微软雅黑字体下实测；`mv.py` 字号写死 84pt/150pt 面向 1080p 调校，640x360 仅作为快速
  功能冒烟验证而非最终排版效果。外部 RVC/UVR 换声后端（`audio.py`）与 After Effects 混合渲染（`hybrid.py`）未实跑。
  CI 模板在 `ci/test.yml`（复制到 `.github/workflows/` 启用），尚未在 GitHub Actions 上运行。

## 许可证

MIT