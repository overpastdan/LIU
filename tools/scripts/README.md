# Scripts

The code behind the LIU window. Run scripts with `python -E -P` (ignores `PYTHON*` env vars and omits the current working directory from `sys.path`, while still keeping user `site-packages`).

## The window

| File | What it does |
| --- | --- |
| `gui.py` | The `App` class: builds the window zone by zone and wires the controls to the workers. Start the app with this file. |
| `timeline.py` | The timeline part of `App`: S and E markers, previews, dragging, typed frames and steps. |
| `tutorial.py` | The guided tour part of `App`: the welcome card and the step-by-step highlight. |
| `theme.py` | Colour palettes (light, dark, black OLED), fonts and ttk styles. |
| `helpers.py` | Pure helpers: frame numbers, output names, settings file, setup check, tutorial steps. No widgets. |
| `workers.py` | Background work: ffmpeg probes and previews, the loop search, and the render job with cancel. |
| `preview.py` | Single-frame previews (ffmpeg only). |
| `display.py` | Reads the main monitor's size and refresh rate on Windows. |
| `config.py` | Paths, and the Python used for child processes (`SMOOTH_PYTHON`, else the running Python). |

## The pipeline

| File | What it does |
| --- | --- |
| `smoothgpu.py` | The render: decodes frames, upscales them, interpolates with RIFE, and encodes with ffmpeg. |
| `jobs.py` | Frame planning for `smoothgpu.py` (which source frames make each output frame). No GPU needed. |
| `loopfind.py` | Finds the part of a clip that loops most smoothly ("Find best loop point"). |
| `lockcam.py` | Locks the camera: removes zoom, pan and shake ("Lock camera"). |
| `models.py` | Model registry: status, safe loading, and checked downloads. `python -E -P models.py status` lists them. |

## Command line

### Render (upscale + interpolate + encode)

    python -E -P smoothgpu.py loop   <src> <out_prefix> <start> <end>
    python -E -P smoothgpu.py linear <src> <out_prefix> <start> <end> [cuts]

Frames are counted from 0 and `end` is not included. Optional `cuts` is a comma-separated list of scene-cut frame
numbers (e.g. `242,698`) that RIFE will not interpolate across. The output is `<out_prefix>_10bit.mp4` (10-bit HEVC) or
`<out_prefix>.mp4` (8-bit H.264). Settings come from environment variables:

- `UPSCALE`: `animevideo`, `realesrgan_x4plus` or `none`. The model must already be downloaded (the window does that).
- `INTERPOLATE`: `1` (default) or `0` (keep the source frames and frame rate).
- `DEDUP`: `1` (default, merge held drawings and camera-only pans for smoother anime/loop motion) or `0` (keep every source frame as-is).
- `OUT_FPS` (default 240) and `RES` (output height, default 1440).
- `ENCODES`: `10bit` (default), `8bit` or `both`.
- `RETIME` (default 1): steady on-screen speed in loop mode. `0` keeps the original timing.

The docstring at the top of `smoothgpu.py` lists the rest.

### Find best loop points

    python -E -P loopfind.py <src> <fps> [lo_s hi_s]

Prints progress and the top seamless loop candidates (`LOOP <start> <end> <seam>` and `CAND ...`).

### Lock camera

    python -E -P lockcam.py <in.mp4> <out.mp4>

Opens the first frame so you can drag a box over the still background (press Enter to run). Pass `--auto-roi` to skip
the box picker, `--start <n> --end <n>` for a frame range, `--no-loop` for non-looping clips, or `--fps <rate>` to
override frame rate.

### Model status

    python -E -P models.py status

## Tests

    python -E -P -m unittest discover -s . -p "test_[!e]*.py"

These check the logic and need numpy, torch, opencv-python (`cv2`), scipy, and ffmpeg (plus spandrel for full model-file load checks), but no GPU. `test_e2e.py` renders small clips on the GPU and needs the model files:

    python -E -P -m unittest discover -s . -p "test_e2e.py"
