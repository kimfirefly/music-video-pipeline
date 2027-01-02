# music-video-pipeline (mv.py)

One command from "I picked a song" to a finished music video:

**timeline → render → check**, with a resumable `state.json` in between.

The default renderer is plain **ffmpeg** — no After Effects, no GUI, no GUI licence prompts.
AE is only an optional extra-quality route (see *Hybrid rendering*).

## Requirements

| Dependency | Notes |
|---|---|
| Python 3.9+ | standard library only for the core pipeline |
| ffmpeg **with `drawtext`** | needs `libfreetype`; a build without it cannot render text |
| ffprobe | comes with the same ffmpeg distribution |
| Pillow | for the gradient overlay and the pixel-level self-check (`pip install -r requirements.txt`) |

If ffmpeg / ffprobe are not on `PATH`, point the tool at them:

```bash
export MV_FFMPEG=/path/to/ffmpeg.exe
export MV_FFPROBE=/path/to/ffprobe.exe
```

## Quick start

The repository ships a synthetic demo job, so it runs out of the box:

```bash
python mv.py run --job jobs/example.json
```

That produces:

- `out/demo.mp4` — the finished video
- `~/mvwork/work/demo/` (override with `MV_WORK`) — `timeline.json`, `texts/*.txt`,
  `overlay.png`, extracted frames, `contact_sheet.png`, `check.json`, `state.json`

Run the steps individually:

```bash
python mv.py timeline --job jobs/example.json   # duration + vocal onset -> lyric timeline
python mv.py render   --job jobs/example.json   # background + push-in + titles + mix -> MP4
python mv.py check    --job jobs/example.json   # ffprobe + frame sampling + sharpness + subtitle check
```

> The work directory is deliberately kept on an **ASCII path without spaces**: ffmpeg filter arguments
> break on paths that contain spaces or colons. Override it with `MV_WORK`.

## Job file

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

| Field | Meaning |
|---|---|
| `name` | work directory name (`<MV_WORK>/work/<name>/`) |
| `title` / `subtitle` / `footer` | optional text blocks |
| `audio` | source audio; relative paths resolve against the job file, then against the repo root |
| `bg` | background image (a video works too if you adapt the `cover` filter) |
| `lyrics` | list of `{text}` or `{text, start, dur}`; without `start` the lines are laid out from `lead_in` |
| `lead_in` / `line_dur` / `line_gap` | linear lyric layout |
| `max_duration` | render only the first N seconds (useful for a quick sample) |
| `cbr` | force CBR close to the target bitrate (not needed for a static cover) |
| `out` | output path; relative paths resolve against the repo root |

## What `check` actually verifies

It is not a no-op "the file exists" check. It probes the output with ffprobe, samples frames at the
*midpoint of every lyric line* (so it really tests "the subtitle was on screen when it should be"),
plus the head and the tail, then checks:

- no black / unrendered frames (mean luma per frame)
- every lyric line produced visible pixels in the lower third
- output resolution matches the job `width` x `height`
- sharpness (Laplacian variance of the sampled frames) — because a static cover at a low bitrate is
  *not* blurry, and bitrate alone would be a misleading signal
- an audio stream is present
- a 2x2 contact sheet for visual review

## Audio helpers (`audio.py`)

Stem separation (UVR) and voice conversion (RVC) as **command generators with an executable wrapper**:
if the backend is installed it runs, otherwise it prints the exact command to copy.

```bash
python audio.py info
python audio.py stems --in song.wav --out ~/mvwork/work/x/stems
python audio.py cover --in stems/vocals.wav --out conv.wav --model rvc_models/xxx.pth
```

Notes: `audio-separator` for the separation backend, `rvc-python` for the conversion backend, and the
torch build should match your CUDA version (cu128 series is the safe choice — older cu118 builds have
been observed hard-crashing the whole process inside the vocoder on some GPUs). Intermediate files must
live on an ASCII path: RVC's faiss does not handle non-ASCII paths.

## Hybrid rendering (`hybrid.py`)

Optional route for a nicer look: let After Effects render only the *visual* element (for example a
black-background vinyl loop), and let ffmpeg do everything data-driven (title, lyrics, waveform, mix).

```bash
aerender -project <work>/ae/tpl.aep -comp "唱片封面" -s 0 -e 119 -output <work>/ae/elems/vinyl.mp4
python hybrid.py --job jobs/example.json --vinyl <work>/ae/elems/vinyl.mp4 --out out/example-hybrid.mp4
```

The position of the vinyl inside the 1920x1080 frame is hard-coded in `DISC_CROP` — re-measure it when
you change the AE template. The mask and the vinyl clip must have the same size, otherwise `alphamerge`
drops the stream.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `MV_WORK` | `~/mvwork` | scratch directory; keep it ASCII and space-free |
| `MV_FFMPEG` | `ffmpeg` | ffmpeg executable |
| `MV_FFPROBE` | `ffprobe` | ffprobe executable |
| `MV_FONT_TITLE_SRC` | `SystemRoot/Fonts/msyhbd.ttc` (or `~/fonts/msyhbd.ttc` without `SystemRoot`) | title font (copied into the work dir) |
| `MV_FONT_BODY_SRC` | `SystemRoot/Fonts/msyh.ttc` (or `~/fonts/msyh.ttc` without `SystemRoot`) | body font |
| `MV_RVC_BUNDLE` | *(unset)* | optional RVC GUI bundle directory |

## Known limitations

1. **Static cover + slow push-in** — not a real animated MV. For moving footage, replace `bg` with a
   video and swap the `cover` filter chain (`scale`/`crop` instead of `zoompan`).
2. **Lyrics appear per line**, not per syllable. Per-syllable karaoke needs ASS `\kf`, and the
   `drawtext` route would need one filter per character.
3. **No AI voice conversion by default** — the pipeline uses the original track unless you run
   `audio.py cover` yourself.
4. **Windows-oriented**: the default fonts are Microsoft YaHei, and the `drawtext` filter needs a build
   with `libfreetype`. Point the font variables at any TTF/TTC on other platforms.

## Testing

Offline unit tests (no ffmpeg needed, writes only to temporary directories):

```bash
python -B -m unittest discover -s tests -v
```

Real ffmpeg/ffprobe end-to-end integration tests (in `integration_tests/`, not picked up by the default
`tests/` discovery; skipped automatically if ffmpeg with `drawtext` or ffprobe is missing):

```bash
export MV_FFMPEG=/path/to/ffmpeg
export MV_FFPROBE=/path/to/ffprobe
export MV_WORK=/tmp/mvwork          # ASCII path without spaces
export MV_FONT_TITLE_SRC=/path/to/font.ttf   # optional; CJK-capable font recommended for Chinese lyrics
export MV_FONT_BODY_SRC=/path/to/font.ttf
python -B -m unittest discover -s integration_tests -v
```

What the integration tests assert: full `timeline` -> `render` -> `check` on a 640x360 24 fps short job
(English + Chinese lyrics), mp4 existence, ffprobe duration within 0.6 s of the timeline duration,
frame size and non-black pixel stats at three timestamps (pure background after the 0.8 s fade-in vs.
two lyric midpoints), pixel difference between frames proving subtitles render over time, and
unchanged SHA-256 of `assets/demo.wav` / `assets/demo.png`. Scenario 2 renders the bundled
`jobs/example.json` at 1920x1080 via `run` (timeout 180 s) and never skips on timeout.

### Testing scope and verification status

- **Offline unit tests — verified locally**: 24 unit tests (`python -B -m unittest discover -s tests -v`,
  result: `Ran 24 tests`, `OK`, 0 skipped) covering timeline layout (including cumulative placement
  with custom per-line `dur`), job validation (missing/nonexistent `audio`/`bg`, empty `lyrics`,
  negative `lead_in`/`line_gap`, zero `line_dur`/`fps`), `silencedetect` parsing, `ffprobe` error and
  bad-JSON handling, `drawtext` filter escaping/quoting and command construction (including the
  short-line fade-envelope clamp so lines shorter than 2x fade still reach full opacity), `check` frame
  heuristics on synthetic Pillow frames, and CLI/env isolation (subprocess pipes decoded explicitly
  as UTF-8 so non-UTF-8/GBK locale mismatches do not break `stderr` reading).
- **Real FFmpeg integration tests — executed and passing locally**: 2 tests
  (`Ran 2 tests`, `OK`, 0 skipped) on Windows with an FFmpeg N-92722 build (`libx264` + `drawtext`/
  `libfreetype` present) and ffprobe, all outputs written only to temporary directories:
  - 640x360 24 fps short job (2 short lyric lines, English + Chinese): mp4 rendered (771,117 bytes),
    ffprobe duration `15.958 s` vs timeline `15.900 s` (within tolerance); `check` passed
    `黑帧/未渲染` and `每句歌词在框内(2 帧)`; sampled frame luma stddev > 10 and pixel-diff ratios vs
    the pure-background frame were `0.1161` and `0.1910` (> 0.001). Input `demo.wav`/`demo.png`
    SHA-256 unchanged before and after.
  - Full 1920x1080 `jobs/example.json` via `run` (timeline -> render -> check): completed end-to-end
    with ffprobe duration `15.900 s` and verified `1920x1080` resolution; measured wall cost was
    `20.53 s` and `89.94 s` across two independent full runs on this machine.
- **Scope limits**: verified on Windows with Microsoft YaHei fonts; text point sizes in `mv.py`
  (84 pt lyrics / 150 pt title) are tuned for 1080p, so the 640x360 run is a functional smoke render,
  not a final typography layout. External RVC/UVR voice backends (`audio.py`) and After Effects
  hybrid rendering (`hybrid.py`) were not executed. CI workflow template is in `ci/test.yml` (copy to
  `.github/workflows/` to enable on GitHub Actions); it has not been run on GitHub Actions yet.

## License

MIT