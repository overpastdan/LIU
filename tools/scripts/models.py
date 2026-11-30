"""Model registry: check status, list choices, and download weights on first use.

Upscale weights go to tools/upscale-models/, the RIFE weights to tools/rife-torch/models/. Neither is part of the repo.
Only the https URLs listed in MODELS are downloaded. Files are never run: they are read only with safe settings
(read_weights: safetensors, or torch.load with weights_only=True, which refuses pickled code), then dropped.

Every download is checked against the SHA-256 recorded for it. A file already in place is checked the same way.
"""
import hashlib
import socket
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import urlopen

MODEL_DIR = Path(__file__).resolve().parent.parent / "upscale-models"
RIFE_DIR = Path(__file__).resolve().parent.parent / "rife-torch" / "models"

MODELS = {
    "animevideo": {
        "file": "realesr-animevideov3.pth",
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-animevideov3.pth",
        "sha256": "b8a8376811077954d82ca3fcf476f1ac3da3e8a68a4f4d71363008000a18b75d",
        "verified": True,
        "size_mb": 2.4,
        "license": "BSD-3-Clause",
        "label": "anime video (realesr-animevideov3)",
        "source": "GitHub, xinntao/Real-ESRGAN release v0.2.5.0 (the model's authors)",
    },
    "realesrgan_x4plus": {
        "file": "RealESRGAN_x4plus.pth",
        "url": "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
        "sha256": "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1",
        "verified": True,
        "size_mb": 67,
        "license": "BSD-3-Clause",
        "label": "general photo 4x (RealESRGAN x4plus)",
        "source": "GitHub, xinntao/Real-ESRGAN release v0.1.0 (the model's authors)",
    },
    "rife": {
        "file": "flownet_v4.26.heavy.pkl",
        "dir": RIFE_DIR,
        "url": "https://github.com/HolyWu/vs-rife/releases/download/model/flownet_v4.26.heavy.pkl",
        "sha256": "4cc518e172156ad6207b9c7a43364f518832d83a4325d484240493a9e2980537",
        "verified": True,
        "size_mb": 24,
        "license": "MIT",
        "label": "frame interpolation (RIFE 4.26 heavy)",
        "source": "GitHub, HolyWu/vs-rife model release (weights from hzwer/Practical-RIFE)",
    },
}

BUILTIN = {
    "animevideo": ("anime", "video and GIF", "Anime model (realesr-animevideov3)"),
    "realesrgan_x4plus": ("real", "video and GIF", "Real model (RealESRGAN x4plus)"),
}
STYLES = ("anime", "real")
USER_SUFFIXES = (".pth", ".safetensors", ".pt")


class TruncatedDownload(RuntimeError):
    """The server ended the download before the announced length."""


class ChecksumMismatch(RuntimeError):
    """The downloaded file does not have the published SHA-256."""


class ModelLoadError(RuntimeError):
    """A file in the models folder could not be loaded by spandrel."""


def model_path(key):
    entry = MODELS[key]
    return Path(entry.get("dir", MODEL_DIR)) / entry["file"]


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def is_ready(key):
    path = model_path(key)
    if not path.is_file():
        return False
    expected = MODELS[key]["sha256"]
    return expected is None or _sha256(path) == expected


def _download(url, dest, expected, is_cancelled=None):
    if urlparse(url).scheme != "https":
        raise RuntimeError(f"refusing non-https URL: {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    ok = False
    try:
        # Scheme is validated as https above and after redirect.
        with urlopen(url, timeout=60) as resp:  # nosec B310
            final_url = getattr(resp, "geturl", lambda: url)()
            if urlparse(final_url).scheme != "https":
                raise RuntimeError(f"refusing non-https redirect: {final_url}")
            try:
                total = int(resp.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            with open(tmp, "wb") as out:
                done, next_mark = 0, 10
                while True:
                    if is_cancelled and is_cancelled():
                        raise RuntimeError("download cancelled")
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    out.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if total:
                        while next_mark <= 100 and done * 100 // total >= next_mark:
                            print(f"  {next_mark}%", flush=True)
                            next_mark += 10
        if total and done != total:
            raise TruncatedDownload(f"download of {dest.name} stopped early: got {done} of {total} bytes")
        actual = h.hexdigest()
        if expected is not None and actual != expected:
            raise ChecksumMismatch(f"SHA-256 mismatch for {dest.name}: expected {expected}, got {actual}")
        if expected is None:
            print("  note: no SHA-256 on record for this file, not verified", flush=True)
        tmp.replace(dest)
        ok = True
    finally:
        if not ok and tmp.exists():
            tmp.unlink()


def manual_message(key):
    """Plain text telling the user to place a model file by hand."""
    entry = MODELS[key]
    return (f"The model {entry['label']} cannot be downloaded automatically: no official source is set up for it. "
            f"Place {entry['file']} in this folder by hand: {model_path(key).parent}")


PLAIN = {
    "animevideo": ("Anime style upscaler (for videos and GIFs)", "BSD 3-clause: free use, commercial use allowed", None),
    "realesrgan_x4plus": ("Photo style upscaler (4x)", "BSD 3-clause: free use, commercial use allowed", None),
    "rife": ("Frame interpolation model (RIFE, makes motion smoother)", "MIT: free use, commercial use allowed",
             None),
}


def ensure(key, confirm, is_cancelled=None):
    if is_cancelled and is_cancelled():
        raise RuntimeError("download cancelled")
    if is_ready(key):
        return model_path(key)
    entry = MODELS[key]
    if entry["url"] is None:
        raise RuntimeError(manual_message(key))
    host = urlparse(entry["url"]).hostname
    plain, licence_words, note = PLAIN[key]
    checksum = ("Checksum: checked against the hash of the official release file." if entry["sha256"] is not None
                else "Checksum: not checked. Only the file size is checked.")
    lines = [
        f"Download: {plain}.",
        f"Size: about {entry['size_mb']} MB.",
        f"From: {host}.",
    ]
    if note:
        lines.append(note)
    lines += [
        f"Licence: {licence_words}.",
        checksum,
        "",
        f"It is saved once in: {model_path(key).parent}",
        "Download now?",
    ]
    msg = "\n".join(lines)
    if not confirm(msg):
        raise RuntimeError("download cancelled" if (is_cancelled and is_cancelled()) else "download declined")
    if is_cancelled and is_cancelled():
        raise RuntimeError("download cancelled")
    _download(entry["url"], model_path(key), entry["sha256"], is_cancelled=is_cancelled)
    return model_path(key)


def _name(key):
    """Plain name for a built-in key, or the file name for anything else."""
    if key in BUILTIN:
        return BUILTIN[key][2]
    if key in MODELS:
        return MODELS[key]["label"]
    return str(key)


def describe_failure(key, exc):
    """One plain sentence that names the real cause of a failed download or load."""
    name = _name(key)
    text = str(exc)
    if text in ("download declined", "download cancelled"):
        return "The download was cancelled. Nothing was downloaded."
    if isinstance(exc, ChecksumMismatch):
        return (f"{name}: the downloaded file failed its checksum, so it was deleted. Try again. If it fails again, "
                "the source file may have changed.")
    if isinstance(exc, TruncatedDownload):
        return f"{name}: the download stopped early, so the partial file was deleted. Check the connection and try again."
    if isinstance(exc, HTTPError):
        return (f"{name}: the server refused the download (HTTP {exc.code}). The file may have moved. "
                "Check the source in the README, or place the file by hand.")
    if isinstance(exc, URLError):
        reason = exc.reason
        if isinstance(reason, TimeoutError):
            return f"{name}: the download timed out. Check the connection and try again."
        if isinstance(reason, socket.gaierror) or "getaddrinfo" in str(reason).lower():
            return f"{name}: no network connection (the server name could not be found). Check your internet connection."
        return f"{name}: could not connect to the download server ({reason}). Check your internet connection and try again."
    if isinstance(exc, TimeoutError):
        return f"{name}: the download timed out. Check the connection and try again."
    if isinstance(exc, FileNotFoundError):
        folder = model_path(key).parent if key in MODELS else MODEL_DIR
        return f"{name}: file not found ({exc.filename or text}). Place the file in {folder}."
    if isinstance(exc, ModelLoadError):
        if text.startswith("refused"):
            return f"{name}: the file was refused for safety, so it was not loaded ({text})."
        if "architecture" in text.lower():
            return f"{name}: the file has an architecture this app cannot run ({text})."
        return f"{name}: the file cannot be loaded ({text})."
    if key in MODELS and MODELS[key]["url"] is None:
        return manual_message(key)
    return f"{name}: {text or type(exc).__name__}"


def ensure_chain(keys, confirm, is_cancelled=None):
    for key in keys:
        if key not in MODELS:
            raise RuntimeError(f"unknown model '{key}': it is not in models.py")
        if not is_ready(key) and MODELS[key]["url"] is None:
            raise RuntimeError(manual_message(key))
    paths = []
    for key in keys:
        try:
            paths.append(ensure(key, confirm, is_cancelled=is_cancelled))
        except RuntimeError as e:
            if str(e) in ("download declined", "download cancelled"):
                raise
            raise RuntimeError(describe_failure(key, e)) from e
        except Exception as e:
            raise RuntimeError(describe_failure(key, e)) from e
    return paths


_probe_cache = {}


def read_weights(path):
    """The state dict of a .safetensors / .pth / .pt file, read with safe settings only: safetensors, or torch.load
    with weights_only=True, which refuses pickled code. A file it refuses raises ModelLoadError("refused: ...")."""
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(str(path))
    if path.suffix.lower() == ".safetensors":
        from safetensors.torch import load_file
        try:
            return load_file(str(path))
        except Exception as e:
            raise ModelLoadError(f"refused: {path.name} cannot be read with safe settings "
                                 f"({type(e).__name__}: {e})") from e
    import torch
    try:
        return torch.load(str(path), map_location="cpu", weights_only=True)
    except Exception as e:
        raise ModelLoadError(f"refused: {path.name} cannot be read with safe settings "
                             f"({type(e).__name__}: {e})") from e


def probe_file(path):
    """Check that a file loads with safe settings (read_weights, then spandrel), on the CPU, read-only. Returns a dict
    with status and either scale/arch ("ok") or error text. The loaded model is dropped at once; only the result is kept."""
    path = Path(path)
    st = path.stat()
    sig = (str(path), st.st_size, st.st_mtime_ns)
    if sig in _probe_cache:
        return _probe_cache[sig]
    try:
        sd = read_weights(path)
    except ModelLoadError as e:
        info = {"status": "refused", "error": str(e), "scale": None, "arch": None}
        _probe_cache[sig] = info
        return info
    except ImportError as e:
        return {"status": "cannot check", "error": f"package not installed ({e})", "scale": None, "arch": None}
    try:
        from spandrel import ModelLoader
    except ImportError as e:
        return {"status": "cannot check", "error": f"spandrel is not installed ({e})", "scale": None, "arch": None}
    try:
        import spandrel_extra_arches
        spandrel_extra_arches.install(ignore_duplicates=True)
    except Exception:
        pass
    try:
        for k in ("params_ema", "params", "state_dict", "model"):
            if isinstance(sd, dict) and k in sd and isinstance(sd[k], dict):
                sd = sd[k]
                break
        desc = ModelLoader().load_from_state_dict(sd)
        info = {"status": "ok", "error": None, "scale": desc.scale, "arch": desc.architecture.name}
        del desc, sd
    except Exception as e:
        msg = str(e) or type(e).__name__
        status = "unsupported" if "architecture" in msg.lower() else "cannot load"
        info = {"status": status, "error": msg, "scale": None, "arch": None}
    _probe_cache[sig] = info
    return info


def _builtin_option(key):
    style, kind, label = BUILTIN[key]
    entry = MODELS[key]
    path = model_path(key)
    opt = {"key": key, "label": label, "file": entry["file"], "path": str(path), "style": style, "kind": kind,
           "scale": None, "arch": None, "error": None}
    if path.is_file():
        info = probe_file(path)
        opt.update(scale=info["scale"], arch=info["arch"], error=info["error"])
        if info["status"] == "ok":
            opt["status"] = "downloaded" if entry["url"] else "placed by hand"
        else:
            opt["status"] = info["status"]
    else:
        opt["status"] = "download available" if entry["url"] else "manual only"
    return opt


def _user_files():
    if not MODEL_DIR.is_dir():
        return []
    built_in = {e["file"] for e in MODELS.values()}
    return [p for p in sorted(MODEL_DIR.iterdir())
            if p.is_file() and p.suffix.lower() in USER_SUFFIXES and p.name not in built_in]


def _user_style(path):
    name = path.name.lower()
    if "anime" in name:
        return "anime"
    if "real" in name:
        return "real"
    return "other"


def _user_option(path):
    info = probe_file(path)
    return {"key": None, "label": path.name, "file": path.name, "path": str(path), "style": _user_style(path),
            "kind": "unknown", "status": "placed by hand" if info["status"] == "ok" else info["status"],
            "scale": info["scale"], "arch": info["arch"], "error": info["error"]}


def list_options(style):
    """Choices for the Style box. style is "anime" or "real". Each option is a dict with: key (None for a user file),
    label, file, path, style, kind ("video", "GIF", "video and GIF" or "unknown"), status, scale, arch, error.
    status is one of: downloaded, placed by hand, download available, manual only, refused, cannot load,
    unsupported, cannot check."""
    if style not in STYLES:
        raise ValueError(f"style must be one of {STYLES}, not {style!r}")
    options = [_builtin_option(k) for k in BUILTIN if BUILTIN[k][0] == style]
    options += [_user_option(p) for p in _user_files() if _user_style(p) == style]
    return options


def list_other():
    """User files in the models folder whose name has neither "anime" nor "real". Same dict shape as list_options."""
    return [_user_option(p) for p in _user_files() if _user_style(p) == "other"]


if __name__ == "__main__":
    if sys.argv[1:] != ["status"]:
        print("usage: python models.py status")
        sys.exit(1)
    for key in MODELS:
        state = "ready" if is_ready(key) else "missing"
        hashed = "hash-verified" if MODELS[key]["sha256"] else "not hash-verified"
        print(f"{key:18} {state:8} {hashed:17} {model_path(key)}")
