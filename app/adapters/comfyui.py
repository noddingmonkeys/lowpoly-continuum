"""Minimal ComfyUI HTTP client used by the video adapter.

The workflow file is an API-format graph exported from ComfyUI (Save → Export
(API)). Any string value may contain these tokens:

  {{IMAGE}} {{PROMPT}} {{NEGATIVE}} {{SEED}} {{WIDTH}} {{HEIGHT}}
  {{FRAMES}} {{FPS}} {{SECONDS}}

This keeps the app model-agnostic: LTX-Video, Wan 2.2, Hunyuan, etc. can all be
driven by swapping the template.
"""
from __future__ import annotations

import json
import mimetypes
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

from .. import media


def _request_json(url: str, data: bytes | None = None, headers: dict[str, str] | None = None, timeout: float = 30) -> Any:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return json.loads(raw.decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:2000]
        raise RuntimeError(f"ComfyUI HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"ComfyUI is not reachable at {url}: {exc.reason}") from exc


def upload_image(base_url: str, path: str | Path) -> str:
    path = Path(path)
    boundary = "----LPC" + uuid.uuid4().hex
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    parts = []
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n".encode())
    parts.append(
        (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{path.name}\"\r\n"
            f"Content-Type: {mime}\r\n\r\n"
        ).encode()
    )
    parts.append(path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    body = b"".join(parts)
    req = urllib.request.Request(
        base_url.rstrip("/") + "/upload/image",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            info = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"ComfyUI image upload failed ({exc.code}): {exc.read().decode('utf-8', 'replace')[:1000]}") from exc
    name = info.get("name") or path.name
    sub = info.get("subfolder") or ""
    return f"{sub}/{name}" if sub else name


def _replace_tokens(value: Any, tokens: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        return {k: _replace_tokens(v, tokens) for k, v in value.items()}
    if isinstance(value, list):
        return [_replace_tokens(v, tokens) for v in value]
    if isinstance(value, str):
        out = value
        for key, token in tokens.items():
            out = out.replace("{{" + key + "}}", str(token))
        # Allow numeric strings to become real numbers if the entire value was a token.
        if out.strip() in {"0", "1"} or (out.strip().lstrip("-").isdigit()):
            try:
                return int(out)
            except ValueError:
                pass
        try:
            if out.strip().replace(".", "", 1).lstrip("-").isdigit() and "." in out:
                return float(out)
        except ValueError:
            pass
        return out
    return value


def load_template(path: str | Path) -> dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "prompt" in data and isinstance(data["prompt"], dict):
        data = data["prompt"]
    if not isinstance(data, dict):
        raise RuntimeError("ComfyUI workflow must be an API-format JSON object")
    return data


def generate(
    *,
    base_url: str,
    workflow_path: str | Path,
    reference_image: str | Path,
    prompt: str,
    negative: str,
    width: int,
    height: int,
    frames: int,
    fps: int,
    seconds: float,
    seed: int,
    timeout: float = 1800,
) -> dict[str, Any]:
    base_url = base_url.rstrip("/")
    image_name = upload_image(base_url, reference_image)
    template = load_template(workflow_path)
    tokens = {
        "IMAGE": image_name,
        "PROMPT": prompt,
        "NEGATIVE": negative,
        "SEED": int(seed),
        "WIDTH": int(width),
        "HEIGHT": int(height),
        "FRAMES": int(frames),
        "FPS": int(fps),
        "SECONDS": float(seconds),
    }
    workflow = _replace_tokens(template, tokens)
    client_id = "lowpoly-" + uuid.uuid4().hex[:10]
    submit = _request_json(
        base_url + "/prompt",
        data=json.dumps({"prompt": workflow, "client_id": client_id}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        timeout=60,
    )
    prompt_id = submit.get("prompt_id")
    if not prompt_id:
        raise RuntimeError(f"ComfyUI rejected the workflow: {submit}")
    started = time.time()
    history: dict[str, Any] = {}
    while time.time() - started < timeout:
        try:
            data = _request_json(base_url + f"/history/{prompt_id}", timeout=30)
        except RuntimeError:
            data = {}
        if prompt_id in data:
            history = data[prompt_id]
            status = (history.get("status") or {}).get("status_str")
            if status in {"success", "error"}:
                break
        time.sleep(1.5)
    if not history:
        raise RuntimeError(f"ComfyUI timed out after {int(timeout)}s (prompt {prompt_id})")
    status = (history.get("status") or {}).get("status_str")
    if status != "success":
        messages = (history.get("status") or {}).get("messages") or []
        raise RuntimeError(f"ComfyUI generation failed: {status} {str(messages)[-1200:]}")
    return {"history": history, "prompt_id": prompt_id, "base_url": base_url}


def download_output(history: dict[str, Any], base_url: str, out_path: str | Path, fps: int) -> dict[str, Any]:
    outputs = history.get("outputs") or {}
    candidates: list[dict[str, Any]] = []
    for node_out in outputs.values():
        for key in ("videos", "gifs", "images"):
            for item in node_out.get(key) or []:
                if isinstance(item, dict) and item.get("filename"):
                    candidates.append(item)
    if not candidates:
        raise RuntimeError("ComfyUI finished but returned no image/video outputs")
    video_like = [c for c in candidates if Path(c["filename"]).suffix.lower() in {".mp4", ".webm", ".mov", ".mkv", ".gif"}]
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if video_like:
        chosen = video_like[0]
        query = urllib.parse.urlencode(
            {
                "filename": chosen["filename"],
                "subfolder": chosen.get("subfolder", ""),
                "type": chosen.get("type", "output"),
            }
        )
        url = base_url.rstrip("/") + "/view?" + query
        raw = urllib.request.urlopen(url, timeout=300).read()
        raw_path = out.with_suffix(Path(chosen["filename"]).suffix or ".mp4")
        raw_path.write_bytes(raw)
        if raw_path.suffix.lower() == ".mp4":
            os.replace(raw_path, out)
        elif raw_path.suffix.lower() == ".gif":
            media.run_ffmpeg(["-i", str(raw_path), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), "-y", str(out)])
            raw_path.unlink(missing_ok=True)
        else:
            media.run_ffmpeg(["-i", str(raw_path), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps), "-an", "-y", str(out)])
            raw_path.unlink(missing_ok=True)
        return {"file": str(out), "source": chosen["filename"], "prompt_id": None}

    images = [c for c in candidates if Path(c["filename"]).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}]
    if not images:
        raise RuntimeError("ComfyUI returned no recognized video or image files")
    images.sort(key=lambda x: x.get("filename", ""))
    tmpdir = out.parent / (out.stem + "_frames")
    tmpdir.mkdir(parents=True, exist_ok=True)
    try:
        for idx, item in enumerate(images):
            q = urllib.parse.urlencode(
                {"filename": item["filename"], "subfolder": item.get("subfolder", ""), "type": item.get("type", "output")}
            )
            data = urllib.request.urlopen(base_url.rstrip("/") + "/view?" + q, timeout=120).read()
            (tmpdir / f"frame_{idx:05d}.png").write_bytes(data)
        media.run_ffmpeg(
            [
                "-framerate",
                str(fps),
                "-i",
                str(tmpdir / "frame_%05d.png"),
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-r",
                str(fps),
                "-an",
                "-y",
                str(out),
            ]
        )
    finally:
        for p in tmpdir.glob("*"):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass
        try:
            tmpdir.rmdir()
        except Exception:
            pass
    return {"file": str(out), "source": images[0]["filename"], "prompt_id": None}
