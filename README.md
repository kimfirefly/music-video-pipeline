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
- `C:/mvwork/work/demo/` (or `~/mvwork/work/demo/` on non-Windows) — `timeline.json`, `texts/*.txt`,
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
- resolution is 1080p
- sharpness (Laplacian variance of the sampled frames) — because a static cover at a low bitrate is
  *not* blurry, and bitrate alone would be a misleading signal
- an audio stream is present
- a 2x2 contact sheet for visual review

## Audio helpers (`audio.py`)

Stem separation (UVR) and voice conversion (RVC) as **command generators with an executable wrapper**:
if the backend is installed it runs, otherwise it prints the exact command to copy.

```bash
python audio.py info
python audio.py stems --in song.wav --out C:/mvwork/work/x/stems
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
aerender -project C:/mvwork/ae/tpl.aep -comp "唱片封面" -s 0 -e 119 -output C:/mvwork/ae/elems/vinyl.mp4
python hybrid.py --job jobs/example.json --vinyl C:/mvwork/ae/elems/vinyl.mp4 --out out/example-hybrid.mp4
```

The position of the vinyl inside the 1920x1080 frame is hard-coded in `DISC_CROP` — re-measure it when
you change the AE template. The mask and the vinyl clip must have the same size, otherwise `alphamerge`
drops the stream.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| `MV_WORK` | `C:\mvwork` (Windows) / `~/mvwork` | scratch directory; keep it ASCII and space-free |
| `MV_FFMPEG` | `ffmpeg` | ffmpeg executable |
| `MV_FFPROBE` | `ffprobe` | ffprobe executable |
| `MV_FONT_TITLE_SRC` | `C:\Windows\Fonts\msyhbd.ttc` | title font (copied into the work dir) |
| `MV_FONT_BODY_SRC` | `C:\Windows\Fonts\msyh.ttc` | body font |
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

## License

MIT