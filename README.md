# LIU: Loop · Interpolate · Upscale

[![Security & Antivirus Scan](https://github.com/overpastdan/LIU/actions/workflows/security.yml/badge.svg)](https://github.com/overpastdan/LIU/actions/workflows/security.yml)
[![Tests](https://github.com/overpastdan/LIU/actions/workflows/ci.yml/badge.svg)](https://github.com/overpastdan/LIU/actions/workflows/ci.yml)

LIU turns anime clips, videos and GIFs into smoother, sharper videos, and finds seamless loops in them.
It adds in-between frames with RIFE, can upscale the picture with an AI model, and can lock the camera so a loop
stays still. The window reads your main monitor's size and refresh rate and uses them as the default output
(for example 1440p at 240 fps on a 240 Hz screen).

Windows only. Needs an NVIDIA graphics card.

## What you need

1. Windows 10 or 11.
2. An NVIDIA GPU with a current driver. The render runs on the GPU (CUDA).
3. Python 3.13 from python.org. Tick "Add python.exe to PATH" when installing.
4. The Python packages, including PyTorch with CUDA (a download of several GB). On first run, `START HERE - LIU.bat`
   (or `tools\advanced\setup.bat`) creates an isolated `.venv` inside the repo folder and installs `requirements.txt`
   into it, leaving your system Python untouched. If [`uv`](https://docs.astral.sh/uv/) is on PATH, setup uses it
   automatically for faster installs and shared wheel caching.
5. ffmpeg and ffprobe on PATH. Install with `winget install Gyan.FFmpeg`, or download a Windows build from
   https://ffmpeg.org/download.html and add its `bin` folder to PATH. Check both in a new terminal:

       ffmpeg -version
       ffprobe -version

6. Optional: `tkinterdnd2` for drag and drop onto the window (`.venv\Scripts\python.exe -m pip install tkinterdnd2`).
   Without it, clicking the square still works.

The AI model files are not part of this repository. The window downloads each one the first time it is needed, after
you say Yes (see "Model files").

## First run

1. Double-click `START HERE - LIU.bat`. On first launch, it finds Python, checks ffmpeg/ffprobe, and asks to create a
   local `.venv` and install the packages from `requirements.txt` (nothing is installed if you answer `n`). Once setup
   finishes, the LIU window opens automatically.
2. You can also run `tools\advanced\setup.bat` directly at any time to check packages, CUDA support, and ffmpeg.
3. If the window does not open at all, run `.venv\Scripts\python.exe tools\scripts\gui.py` in a terminal. The terminal
   shows the reason.

To use an existing Python environment instead of creating `.venv` (for example another venv that already has PyTorch
with CUDA), set the environment variable `SMOOTH_PYTHON` to its `python.exe`.

## Using the window

1. Drop a video or GIF on the square, or click it to browse.
2. Drag the blue S (start) and orange E (end) markers on the timeline, use the + and - buttons, or press
   "Find best loop point".
3. Choose the settings: Style (Upscale: Anime or Real), Motion (Interpolate frames + **Merge held frames**), Camera
   (lock zoom, pan and shake), frames per second and colour quality. Every setting has a `?` button that explains it.
   - **Merge held frames** is on by default for anime and loops: it detects repeated drawings (2s/3s) and camera-only
     pans so RIFE interpolates continuously instead of stuttering on still frames. Untick it (or pass `DEDUP=0` on the
     CLI) for live-action footage or when you want every original frame kept untouched.
4. Choose the output name, folder and file type (MP4 or GIF), then press Render.

The Tutorial button in the header walks through every part of the window. The Details box shows the full log.
Cancel stops a render and deletes the partial file. Closing the window during a render asks before stopping it.

## Model files

| File | Used for | Size | Licence | Source |
| --- | --- | --- | --- | --- |
| `realesr-animevideov3.pth` | Upscale, Anime style | 2.4 MB | BSD-3-Clause | [Real-ESRGAN v0.2.5.0](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0) |
| `RealESRGAN_x4plus.pth` | Upscale, Real style | 67 MB | BSD-3-Clause | [Real-ESRGAN v0.1.0](https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.1.0) |
| `flownet_v4.26.heavy.pkl` | Interpolate frames (RIFE 4.26 heavy) | 24 MB | MIT | [HolyWu/vs-rife model release](https://github.com/HolyWu/vs-rife/releases/tag/model) (weights from [hzwer/Practical-RIFE](https://github.com/hzwer/Practical-RIFE)) |

- Each file is downloaded once, from the source above, after a Yes/No prompt that shows the size, source and licence.
- The releases publish no checksums, so the SHA-256 of each official file is recorded in `tools\scripts\models.py`.
  A download with a different hash is rejected.
- The upscale models are saved in `tools\upscale-models`, the RIFE weights in `tools\rife-torch\models`. Delete them to
  free the space; the window downloads them again when needed.
- You can also place a file there by hand, with exactly the file name in the table.
- Other upscale models: a `.pth`, `.pt` or `.safetensors` file in `tools\upscale-models` whose name contains "anime" or
  "real" is checked with safe settings only (no pickled code) and shown in the Style hover tooltip. Rendering uses
  the built-in models in the table above. Their licences are your responsibility.

## Output and files

- The finished file goes to the folder shown under "Save to". Nothing is written there until the render finishes.
- If a file with the same name exists, the window asks before replacing it.
- The render works in a temporary folder and removes it afterwards. The live progress is written to
  `work\progress.json` in the repo (ignored by git).
- Window settings are saved in `%LOCALAPPDATA%\LIU\settings.json`.

## Troubleshooting

- **"Could not read this file; if it is a valid video, FFmpeg may be missing."**: ffmpeg or ffprobe is not on PATH, or
  the file is not a video or GIF. Check `ffprobe -version` in a new terminal.
- **"The render failed with exit code ..."**: open the Details box. If it mentions CUDA or `torch`, the PyTorch CUDA
  build is missing or there is no NVIDIA GPU. Run `tools\advanced\setup.bat`.
- **A model download message** (stopped, refused, or checksum mismatch): check your internet connection and try again,
  or place the file by hand (see "Model files").
- **Drag and drop does not work**: install `tkinterdnd2`. Clicking the square still works.

## Command line

Every stage of LIU can also be run directly from the command line — rendering (`smoothgpu.py`), loop finding
(`loopfind.py`), camera locking with an interactive background-box picker (`lockcam.py`), and model status checks
(`models.py status`). See [tools/scripts/README.md](tools/scripts/README.md) for commands and environment variables.

## Security

- **No compiled binaries:** every file in this repository is plain-text Python, Batch, or Markdown that you can inspect directly.
- **Automated scanning:** every push runs a ClamAV antivirus scan, a Bandit Python security scan, GitHub CodeQL analysis, and the Windows unit test suite (see the badges above and the **Actions** / **Security** tabs).
- **Safe model loading:** weights are downloaded only after confirmation from official GitHub releases over HTTPS, verified against pinned SHA-256 hashes in `tools\scripts\models.py`, and loaded with `weights_only=True` (no pickled code execution).

## Feedback & issues

Bug reports, feature ideas, and general feedback are very welcome — open an issue on [GitHub Issues](https://github.com/overpastdan/LIU/issues). If something fails during a render, pasting the log from the **Details** box helps a lot.

## License

- The code in this repository is MIT. See `LICENSE`.
- `tools\rife-torch` is based on HolyWu's MIT-licensed RIFE code and keeps its own `LICENSE` file.
- The model files are not included; their licences are listed in "Model files".
