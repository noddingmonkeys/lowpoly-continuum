from __future__ import annotations

import functools
import re
import shutil
import wave
from pathlib import Path
from typing import Any

from .util import run_cmd

_FFMPEG_CACHE: str | None = None


class MediaUnavailable(RuntimeError):
    pass


def ffmpeg_path() -> str:
    global _FFMPEG_CACHE
    if _FFMPEG_CACHE:
        return _FFMPEG_CACHE
    try:
        import imageio_ffmpeg  # type: ignore

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).exists():
            _FFMPEG_CACHE = exe
            return exe
    except Exception:
        pass
    exe = shutil.which("ffmpeg")
    if exe:
        _FFMPEG_CACHE = exe
        return exe
    raise MediaUnavailable(
        "ffmpeg was not found. Install requirements (pip install -r requirements.txt) "
        "or install ffmpeg and make sure it is on PATH."
    )


def has_ffmpeg() -> bool:
    try:
        ffmpeg_path()
        return True
    except MediaUnavailable:
        return False


def ffprobe_path() -> str | None:
    return shutil.which("ffprobe")


def run_ffmpeg(args: list[str], timeout: float = 1800) -> None:
    exe = ffmpeg_path()
    run_cmd([exe, "-hide_banner", "-loglevel", "error", "-y", *args], timeout=timeout)


def extract_frame(video: str | Path, out_png: str | Path, which: str | float = "last") -> Path:
    video = str(video)
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    if which == "first":
        run_ffmpeg(["-i", video, "-frames:v", "1", "-update", "1", str(out)])
    elif which == "last":
        # -sseof seeks relative to EOF. Try progressively larger offsets for very short clips.
        last_err: Exception | None = None
        for offset in ("-0.08", "-0.25", "-0.6"):
            try:
                run_ffmpeg(["-sseof", offset, "-i", video, "-frames:v", "1", "-update", "1", str(out)])
                if out.exists() and out.stat().st_size > 0:
                    return out
            except Exception as exc:  # noqa: BLE001
                last_err = exc
        if last_err:
            raise last_err
    else:
        run_ffmpeg(["-ss", str(float(which)), "-i", video, "-frames:v", "1", "-update", "1", str(out)])
    if not out.exists():
        raise RuntimeError(f"Could not extract a frame from {video}")
    return out


def _parse_ffmpeg_info(stderr: str) -> dict[str, Any]:
    info: dict[str, Any] = {"duration": 0.0, "width": 0, "height": 0, "fps": 0.0, "has_audio": False}
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
    if m:
        info["duration"] = round(int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)), 3)
    m = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", stderr)
    if m:
        info["width"], info["height"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"(\d+(?:\.\d+)?)\s*fps", stderr)
    if m:
        info["fps"] = float(m.group(1))
    info["has_audio"] = bool(re.search(r"Audio:", stderr))
    return info


def video_info(path: str | Path) -> dict[str, Any]:
    path = str(path)
    probe = ffprobe_path()
    if probe:
        try:
            proc = run_cmd(
                [
                    probe,
                    "-v",
                    "error",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    path,
                ],
                check=False,
            )
            import json

            data = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
            info: dict[str, Any] = {"duration": 0.0, "width": 0, "height": 0, "fps": 0.0, "has_audio": False}
            fmt = data.get("format") or {}
            try:
                info["duration"] = round(float(fmt.get("duration") or 0.0), 3)
            except (TypeError, ValueError):
                pass
            for stream in data.get("streams") or []:
                if stream.get("codec_type") == "video" and not info["width"]:
                    info["width"] = int(stream.get("width") or 0)
                    info["height"] = int(stream.get("height") or 0)
                    rate = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "0/1"
                    try:
                        a, b = str(rate).split("/")
                        info["fps"] = round(float(a) / float(b), 3) if float(b) else 0.0
                    except Exception:
                        pass
                if stream.get("codec_type") == "audio":
                    info["has_audio"] = True
            if info["duration"] or info["width"]:
                return info
        except Exception:
            pass
    exe = ffmpeg_path()
    proc = run_cmd([exe, "-hide_banner", "-i", path], check=False)
    return _parse_ffmpeg_info(proc.stderr.decode("utf-8", "replace"))


def wav_duration(path: str | Path) -> float:
    with wave.open(str(path), "rb") as wf:
        rate = wf.getframerate() or 22050
        return round(wf.getnframes() / float(rate), 3)


def to_wav(src: str | Path, out: str | Path, sample_rate: int = 24000) -> Path:
    """Transcode any audio (e.g. Edge MP3) to mono PCM WAV."""
    out_path = Path(out)
    run_ffmpeg(
        [
            "-i",
            str(src),
            "-vn",
            "-ac",
            "1",
            "-ar",
            str(sample_rate),
            "-c:a",
            "pcm_s16le",
            str(out_path),
        ]
    )
    if not out_path.exists():
        raise RuntimeError("ffmpeg audio conversion produced no file.")
    return out_path


def make_silence(path: str | Path, seconds: float, rate: int = 22050) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = max(1, int(round(seconds * rate)))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * frames)
    return path


def pad_wav(path: str | Path, out_path: str | Path, add_seconds: float) -> Path:
    """Append silence to a WAV, preserving its format. Returns out_path."""
    if add_seconds <= 0:
        shutil.copyfile(path, out_path)
        return Path(out_path)
    with wave.open(str(path), "rb") as src:
        nch, sw, rate, nframes = src.getnchannels(), src.getsampwidth(), src.getframerate(), src.getnframes()
        data = src.readframes(nframes)
    extra = int(round(add_seconds * rate))
    silence = b"\x00" * (extra * nch * sw)
    with wave.open(str(out_path), "wb") as dst:
        dst.setnchannels(nch)
        dst.setsampwidth(sw)
        dst.setframerate(rate)
        dst.writeframes(data + silence)
    return Path(out_path)


def mux_audio(video: str | Path, audio: str | Path, out: str | Path) -> None:
    run_ffmpeg(
        [
            "-i",
            str(video),
            "-i",
            str(audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-shortest",
            "-movflags",
            "+faststart",
            str(out),
        ]
    )


def concat_videos(segments: list[str | Path], out: str | Path, fps: int = 24) -> None:
    if not segments:
        raise ValueError("No segments to concatenate")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    list_file = out.parent / (out.stem + ".concat.txt")
    lines = []
    for seg in segments:
        p = Path(seg).resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{p}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    run_ffmpeg(
        [
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-pix_fmt",
            "yuv420p",
            "-r",
            str(fps),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(out),
        ]
    )


def _load_rgb(path: str | Path, size: tuple[int, int] = (64, 64)):
    from PIL import Image

    with Image.open(path) as im:
        return im.convert("RGB").resize(size)


def frame_similarity(path_a: str | Path, path_b: str | Path) -> float:
    """Return 1.0 for identical frames, 0.0 for maximally different (64x64 grayscale MAE)."""
    try:
        a = _load_rgb(path_a).convert("L")
        b = _load_rgb(path_b).convert("L")
        pa, pb = list(a.getdata()), list(b.getdata())
        if not pa:
            return 0.0
        diff = sum(abs(x - y) for x, y in zip(pa, pb)) / len(pa)
        return round(max(0.0, min(1.0, 1.0 - diff / 255.0)), 4)
    except Exception:
        return 0.0


def frame_luma(path: str | Path) -> float:
    try:
        a = _load_rgb(path).convert("L")
        data = list(a.getdata())
        return round(sum(data) / max(1, len(data)), 2)
    except Exception:
        return 0.0


def make_thumbnail(video: str | Path, out_jpg: str | Path, which: str | float = "first") -> bool:
    try:
        tmp = Path(out_jpg).with_suffix(".png")
        extract_frame(video, tmp, which=which)
        from PIL import Image

        with Image.open(tmp) as im:
            im.convert("RGB").save(out_jpg, quality=86)
        tmp.unlink(missing_ok=True)
        return True
    except Exception:
        return False
