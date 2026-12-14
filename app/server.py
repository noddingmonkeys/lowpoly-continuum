from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import traceback
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import hardware, media
from . import endpoints
from .config import ROOT, Settings, load_settings
from .downloads import DownloadManager
from .pipeline import JobManager
from .projects import ProjectManager, public_summary
from .registry import ModelRegistry
from .scriptparse import estimate_speech_seconds, parse_script, split_dialogue
from .tts import synthesize
from .usage import UsageTracker
from .util import estimate_tokens, short, utc_now

STATIC_DIR = ROOT / "app" / "static"


class AppState:
    def __init__(self) -> None:
        self.settings: Settings = load_settings()
        self.usage = UsageTracker(ROOT / "usage.json")
        self.registry = ModelRegistry(self.settings, self.usage)
        self.projects = ProjectManager(self.settings)
        self.downloads = DownloadManager(self.settings, self.registry)
        self.jobs = JobManager(self.settings, self.projects, self.registry, self.usage)
        self._detected: dict[str, Any] | None = None

    def detected_gpu(self) -> dict[str, Any]:
        if self._detected is None:
            self._detected = hardware.detect_gpu()
        return self._detected

    def public_config(self) -> dict[str, Any]:
        detected = self.detected_gpu()
        hw = self.settings.hardware
        return {
            "app": "LowPoly Continuum",
            "version": "0.1.0",
            "root": str(ROOT),
            "ffmpeg": media.has_ffmpeg(),
            "detected_gpu": detected,
            "hardware_profiles": hardware.public_profiles(),
            "hardware": hw,
            "effective_render": hardware.effective_settings(hw),
            "render": self.settings.render,
            "review": self.settings.review,
            "style": self.settings.style,
            "model_defaults": {
                "video": self.settings.models.get("video_default"),
                "tts": self.settings.models.get("tts_default"),
                "lipsync": self.settings.models.get("lipsync_default"),
            },
            "comfyui_endpoints": endpoints.normalized(self.settings),
            "comfyui_active": endpoints.active_id(self.settings),
            "models_settings": {
                k: self.settings.models.get(k)
                for k in (
                    "comfyui_url",
                    "comfyui_workflow",
                    "comfyui_timeout",
                    "video_command",
                    "kokoro_onnx",
                    "kokoro_voices",
                    "tts_command",
                    "piper_bin",
                    "piper_model",
                    "wav2lip_dir",
                    "wav2lip_checkpoint",
                    "lipsync_command",
                )
            },
            "server": self.settings.server,
        }


STATE: AppState | None = None


def state() -> AppState:
    global STATE
    if STATE is None:
        STATE = AppState()
    return STATE


def project_public(project: dict[str, Any]) -> dict[str, Any]:
    data = json.loads(json.dumps(project, ensure_ascii=False))
    pid = data["id"]

    def file_url(rel: str | None) -> str | None:
        if not rel:
            return None
        return f"/api/projects/{pid}/file?path={urllib.parse.quote(rel)}"

    final = data.get("final") or {}
    if final.get("file"):
        final["url"] = file_url(final["file"])
    if final.get("thumbnail"):
        final["thumbnail_url"] = file_url(final["thumbnail"])
    if data.get("stitched"):
        data["stitched_url"] = file_url(data["stitched"])
    for seg in data.get("segments", []):
        seg["audio_url"] = file_url(seg.get("audio"))
        seg["file_url"] = file_url(seg.get("file"))
        seg["base_url"] = file_url(seg.get("base"))
        seg["last_frame_url"] = file_url(seg.get("last_frame"))
        seg["thumbnail_url"] = file_url(seg.get("thumbnail"))
    cfg = data.get("config") or {}
    if cfg.get("reference_image"):
        cfg["reference_url"] = file_url(cfg["reference_image"])
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "LowPolyContinuum/0.1"

    # ------------------------------------------------------------------ plumbing
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        # Keep the console readable; the UI has its own log.
        if "/api/" in (args[0] if args else ""):
            print(f"[http] {args[0]} {args[1]}")
        return

    def _send_json(self, data: Any, status: int = 200) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _error(self, message: str, status: int = 400) -> None:
        self._send_json({"ok": False, "error": message}, status)

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length > 40 * 1024 * 1024:
            raise ValueError("Request body too large")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8") or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON: {exc}") from exc
        return data if isinstance(data, dict) else {"value": data}

    def _query(self) -> dict[str, str]:
        parsed = urllib.parse.urlparse(self.path)
        return {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}

    def _path(self) -> str:
        return urllib.parse.urlparse(self.path).path

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._route_get()
        except KeyError as exc:
            self._error(str(exc).strip("'"), 404)
        except FileNotFoundError as exc:
            self._error(str(exc), 404)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._error(f"{type(exc).__name__}: {exc}", 500)

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._route_post()
        except KeyError as exc:
            self._error(str(exc).strip("'"), 404)
        except ValueError as exc:
            self._error(str(exc), 400)
        except RuntimeError as exc:
            self._error(str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._error(f"{type(exc).__name__}: {exc}", 500)

    def do_PATCH(self) -> None:  # noqa: N802
        try:
            self._route_patch()
        except KeyError as exc:
            self._error(str(exc).strip("'"), 404)
        except ValueError as exc:
            self._error(str(exc), 400)
        except RuntimeError as exc:
            self._error(str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._error(f"{type(exc).__name__}: {exc}", 500)

    def do_DELETE(self) -> None:  # noqa: N802
        try:
            s = state()
            path = self._path()
            m = re.fullmatch(r"/api/endpoints/([^/]+)", path)
            if m:
                endpoints.remove(s.settings, urllib.parse.unquote(m.group(1)))
                s.registry.invalidate()
                return self._send_json(
                    {"ok": True, **endpoints.public_state(s.settings, s.usage, force=True)}
                )
            m = re.fullmatch(r"/api/projects/([^/]+)", path)
            if not m:
                return self._error("Not found", 404)
            pid = m.group(1)
            p = s.projects.project_dir(pid)
            if p.exists():
                shutil.rmtree(p)
            self._send_json({"ok": True})
        except KeyError as exc:
            self._error(str(exc).strip("'"), 404)
        except ValueError as exc:
            self._error(str(exc), 400)
        except Exception as exc:  # noqa: BLE001
            self._error(f"{type(exc).__name__}: {exc}", 500)

    # ------------------------------------------------------------------ GET
    def _route_get(self) -> None:
        s = state()
        path = self._path()
        if path == "/api/health":
            return self._send_json(
                {
                    "ok": True,
                    "ffmpeg": media.has_ffmpeg(),
                    "active_jobs": s.jobs.active(),
                    "time": utc_now(),
                }
            )
        if path == "/api/config":
            return self._send_json({"ok": True, **s.public_config()})
        if path == "/api/models":
            return self._send_json({"ok": True, "models": s.registry.public(force=True)})
        if path == "/api/endpoints":
            return self._send_json({"ok": True, **endpoints.public_state(s.settings, s.usage, force=True)})
        if path == "/api/models/downloads":
            return self._send_json({"ok": True, "downloads": s.downloads.status()})
        if path == "/api/voices":
            from .tts import (
                edge_available,
                list_edge_voices,
                list_kokoro_voices,
                list_windows_voices,
            )

            windows = [
                {
                    "id": v["name"],
                    "name": v["name"],
                    "provider": "windows",
                    "culture": v.get("culture", ""),
                    "gender": v.get("gender", ""),
                    "label": f"{v['name']} · {v.get('gender', '')} (offline)",
                }
                for v in list_windows_voices(force=True)
            ]
            edge = list_edge_voices() if edge_available() else []
            kokoro = list_kokoro_voices()
            return self._send_json(
                {
                    "ok": True,
                    "voices": windows + kokoro + edge,
                    "windows": windows,
                    "kokoro": kokoro,
                    "edge": edge,
                    "ffmpeg": media.has_ffmpeg(),
                }
            )
        if path == "/api/hardware":
            detected = s.detected_gpu()
            return self._send_json(
                {
                    "ok": True,
                    "detected": detected,
                    "profiles": hardware.public_profiles(),
                    "hardware": s.settings.hardware,
                    "effective": hardware.effective_settings(s.settings.hardware),
                }
            )
        if path == "/api/usage":
            return self._send_json({"ok": True, "usage": s.usage.snapshot(), "model_pool": s.registry.public()})
        if path == "/api/projects":
            return self._send_json({"ok": True, "projects": s.projects.list()})
        m = re.fullmatch(r"/api/projects/([^/]+)", path)
        if m:
            project = s.projects.get(m.group(1))
            return self._send_json({"ok": True, "project": project_public(project), "active": s.jobs.runner(m.group(1)) is not None})
        m = re.fullmatch(r"/api/projects/([^/]+)/file", path)
        if m:
            self._serve_project_file(m.group(1), self._query().get("path", ""))
            return
        if path == "/api/file":
            raw = self._query().get("path", "")
            target = Path(raw).resolve()
            allowed = (s.settings.root / "previews").resolve()
            if allowed not in target.parents:
                return self._error("Invalid path", 400)
            if not target.exists() or target.is_dir():
                return self._error("File not found", 404)
            self._serve_path(target, cache="no-store", range_ok=True)
            return
        if path.startswith("/api/"):
            return self._error("Not found", 404)
        self._serve_static(path)

    # ------------------------------------------------------------------ POST
    def _route_post(self) -> None:
        s = state()
        path = self._path()
        if path == "/api/projects":
            body = self._read_json()
            project = s.projects.create(body)
            return self._send_json({"ok": True, "project": project_public(project)}, 201)
        if path == "/api/models/refresh":
            s.registry.reload()
            return self._send_json({"ok": True, "models": s.registry.public(force=True)})
        if path == "/api/models/download":
            body = self._read_json()
            model_id = str(body.get("id") or "").strip()
            if not model_id:
                return self._error("Model id is required", 400)
            return self._send_json({"ok": True, "download": s.downloads.start(model_id)})
        if path == "/api/models/downloads":
            return self._send_json({"ok": True, "downloads": s.downloads.status()})
        if path == "/api/endpoints":
            body = self._read_json()
            endpoint = endpoints.upsert(s.settings, body)
            s.registry.invalidate()
            return self._send_json(
                {"ok": True, "endpoint": endpoint, **endpoints.public_state(s.settings, s.usage, force=True)}
            )
        m = re.fullmatch(r"/api/endpoints/([^/]+)/activate", path)
        if m:
            endpoints.set_active(s.settings, urllib.parse.unquote(m.group(1)))
            s.registry.invalidate()
            return self._send_json(
                {"ok": True, **endpoints.public_state(s.settings, s.usage, force=True)}
            )
        m = re.fullmatch(r"/api/endpoints/([^/]+)/test", path)
        if m:
            endpoint_id = urllib.parse.unquote(m.group(1))
            state_data = endpoints.public_state(s.settings, s.usage, force=True)
            row = next((item for item in state_data["endpoints"] if item["id"] == endpoint_id), None)
            if not row:
                return self._error("GPU endpoint not found", 404)
            return self._send_json({"ok": True, "endpoint": row, **state_data})
        m = re.fullmatch(r"/api/projects/([^/]+)/run", path)
        if m:
            return self._send_json({"ok": True, **s.jobs.start(m.group(1))})
        m = re.fullmatch(r"/api/projects/([^/]+)/cancel", path)
        if m:
            return self._send_json({"ok": True, "cancelled": s.jobs.cancel(m.group(1))})
        m = re.fullmatch(r"/api/projects/([^/]+)/review", path)
        if m:
            body = self._read_json()
            runner = s.jobs.runner(m.group(1))
            if not runner:
                return self._error("Project is not running", 400)
            runner.submit_review(str(body.get("action") or ""), body.get("overrides") or {})
            return self._send_json({"ok": True})
        m = re.fullmatch(r"/api/projects/([^/]+)/segments/(\d+)/voice", path)
        if m:
            body = self._read_json()
            runner = s.jobs.runner(m.group(1))
            if runner:
                seg = runner.regenerate_voice(int(m.group(2)), body)
            else:
                project = s.projects.get(m.group(1))
                seg = _idle_regenerate_voice(s, project, int(m.group(2)), body)
            return self._send_json({"ok": True, "segment": project_public({"id": m.group(1), "segments": [seg], **{"final": {}}})["segments"][0]})
        m = re.fullmatch(r"/api/projects/([^/]+)/voice/retry", path)
        if m:
            runner = s.jobs.runner(m.group(1))
            if not runner:
                return self._error("Project is not running", 400)
            runner.retry_voice_all()
            return self._send_json({"ok": True})
        if path == "/api/tts/preview":
            body = self._read_json()
            return self._send_json({"ok": True, **_preview_voice(s, body)})
        if path == "/api/estimate":
            body = self._read_json()
            return self._send_json({"ok": True, **_estimate(body)})
        if path == "/api/settings/hardware":
            body = self._read_json()
            hw = hardware.sanitize_hardware(body)
            s.settings.raw["hardware"] = hw
            s.settings.save()
            return self._send_json({"ok": True, "hardware": hw, "effective": hardware.effective_settings(hw)})
        if path == "/api/settings/models":
            body = self._read_json()
            allowed = {
                "comfyui_url",
                "comfyui_workflow",
                "comfyui_timeout",
                "video_command",
                "kokoro_onnx",
                "kokoro_voices",
                "tts_command",
                "piper_bin",
                "piper_model",
                "wav2lip_dir",
                "wav2lip_checkpoint",
                "lipsync_command",
                "video_default",
                "tts_default",
                "lipsync_default",
            }
            for key in allowed:
                if key in body:
                    s.settings.raw["models"][key] = body[key]
            s.settings.save()
            s.registry.reload()
            return self._send_json({"ok": True, "models": s.registry.public(force=True)})
        if path == "/api/settings/review":
            body = self._read_json()
            s.settings.raw["review"]["voice"] = bool(body.get("voice", True))
            s.settings.raw["review"]["segments"] = bool(body.get("segments", True))
            s.settings.save()
            return self._send_json({"ok": True, "review": s.settings.raw["review"]})
        return self._error("Not found", 404)

    # ------------------------------------------------------------------ PATCH
    def _route_patch(self) -> None:
        s = state()
        path = self._path()
        m = re.fullmatch(r"/api/projects/([^/]+)", path)
        if m:
            body = self._read_json()
            project = s.projects.update(m.group(1), body)
            return self._send_json({"ok": True, "project": project_public(project)})
        m = re.fullmatch(r"/api/projects/([^/]+)/segments/(\d+)", path)
        if m:
            body = self._read_json()
            runner = s.jobs.runner(m.group(1))
            if runner:
                seg = runner.update_segment(int(m.group(2)), body)
                return self._send_json({"ok": True, "segment": seg})
            project = s.projects.get(m.group(1))
            seg = _idle_update_segment(s, project, int(m.group(2)), body)
            return self._send_json({"ok": True, "segment": seg})
        m = re.fullmatch(r"/api/projects/([^/]+)/characters/(.+)", path)
        if m:
            body = self._read_json()
            name = urllib.parse.unquote(m.group(2))
            runner = s.jobs.runner(m.group(1))
            if runner:
                return self._send_json({"ok": True, "character": runner.update_character(name, body)})
            project = s.projects.get(m.group(1))
            for char in project.get("characters", []):
                if char.get("name") == name:
                    for key in ("voice", "rate", "pitch", "color"):
                        if key in body:
                            char[key] = body[key]
                    s.projects.save(project)
                    return self._send_json({"ok": True, "character": char})
            raise KeyError(f"Unknown character: {name}")
        return self._error("Not found", 404)

    # ------------------------------------------------------------------ files
    def _serve_static(self, path: str) -> None:
        if path in {"", "/"}:
            path = "/index.html"
        rel = path.lstrip("/")
        if rel.startswith("static/"):
            rel = rel[len("static/") :]
        target = (STATIC_DIR / rel).resolve()
        if STATIC_DIR.resolve() not in target.parents and target != STATIC_DIR.resolve():
            return self._error("Not found", 404)
        if not target.exists() or target.is_dir():
            return self._error("Not found", 404)
        self._serve_path(target, cache="public, max-age=300")

    def _serve_project_file(self, project_id: str, rel: str) -> None:
        s = state()
        try:
            target = s.projects.path(project_id, rel)
        except ValueError:
            return self._error("Invalid path", 400)
        if not target.exists() or target.is_dir():
            return self._error("File not found", 404)
        self._serve_path(target, cache="no-store", range_ok=True)

    def _serve_path(self, target: Path, *, cache: str = "no-store", range_ok: bool = False) -> None:
        ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix.lower() == ".mp4":
            ctype = "video/mp4"
        if target.suffix.lower() == ".wav":
            ctype = "audio/wav"
        size = target.stat().st_size
        start = 0
        end = size - 1
        range_header = self.headers.get("Range") if range_ok else None
        status = 200
        if range_header:
            m = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = min(size - 1, int(m.group(2)))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                status = 206
        length = end - start + 1
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", cache)
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with target.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(1024 * 256, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


# ---------------------------------------------------------------------- helpers
def _idle_update_segment(s: AppState, project: dict[str, Any], index: int, body: dict[str, Any]) -> dict[str, Any]:
    for seg in project.get("segments", []):
        if int(seg.get("index", -1)) == index:
            for key in ("prompt", "seed", "text"):
                if key in body:
                    seg[key] = body[key]
            s.projects.save(project)
            return seg
    raise KeyError(f"Segment {index} not found")


def _idle_regenerate_voice(s: AppState, project: dict[str, Any], index: int, body: dict[str, Any]) -> dict[str, Any]:
    # Voice preview for a draft uses the same synthesis path but does not need a running pipeline.
    from .pipeline import PipelineRunner

    runner = PipelineRunner(project, manager=s.projects, registry=s.registry, usage=s.usage, settings=s.settings)
    return runner.regenerate_voice(index, body)


def _preview_voice(s: AppState, body: dict[str, Any]) -> dict[str, Any]:
    text = str(body.get("text") or "").strip()
    if not text:
        raise ValueError("Preview text is empty")
    model_id = str(body.get("tts_model") or "")
    if model_id in {"", "auto"}:
        model, _ = s.registry.resolve("tts", None)
        model_id = model["id"]
    pid = str(body.get("project_id") or "_previews")
    pdir = s.projects.project_dir(pid) / "preview" if body.get("project_id") else s.settings.root / "previews"
    pdir.mkdir(parents=True, exist_ok=True)
    import time

    out = pdir / f"preview_{int(time.time() * 1000)}.wav"
    character = {
        "name": body.get("character") or "PREVIEW",
        "voice": body.get("voice") or "",
        "rate": body.get("rate") or 0,
        "pitch": body.get("pitch") or 0,
    }
    meta = synthesize(
        text,
        out,
        model_id=model_id,
        character=character,
        settings=s.settings.models,
        overrides={"voice": character["voice"], "rate": character["rate"], "pitch": character["pitch"]},
    )
    if body.get("project_id"):
        rel = str(out.relative_to(s.projects.project_dir(pid))).replace("\\", "/")
        url = f"/api/projects/{pid}/file?path={urllib.parse.quote(rel)}"
    else:
        url = "/api/file?path=" + urllib.parse.quote(str(out))
    return {"url": url, "meta": meta}


def _estimate(body: dict[str, Any]) -> dict[str, Any]:
    script = str(body.get("script") or "")
    parsed = parse_script(script)
    hw = hardware.sanitize_hardware(body.get("hardware") or state().settings.hardware)
    eff = hardware.effective_settings(hw)
    max_words = max(6, int(eff["max_segment_seconds"] * 2.3))
    units = []
    for unit in parsed["units"]:
        for chunk in split_dialogue(unit["text"], max_words=max_words):
            units.append({"character": unit["character"], "text": chunk, "seconds": estimate_speech_seconds(chunk)})
    tail = float(state().settings.render["tail_seconds"])
    min_seg = float(state().settings.render["min_segment_seconds"])
    dialogue = sum(
        max(min_seg, min(float(eff["max_segment_seconds"]), u["seconds"] + tail))
        for u in units
    )
    target = max(23.0, min(30.0, float(body.get("target_seconds") or 26.0)))
    holds = 0
    total = dialogue
    while total < target - 0.01:
        add = min(float(state().settings.render["hold_seconds"]), max(2.0, target - total))
        if total + add > 30.6:
            break
        total += add
        holds += 1
    return {
        "title": parsed["title"],
        "characters": parsed["characters"],
        "lines": len(units),
        "dialogue_seconds": round(dialogue, 2),
        "holds": holds,
        "estimated_seconds": round(total, 2),
        "tokens_estimated": estimate_tokens(script),
        "words": parsed["word_count"],
        "effective": eff,
        "max_words": max_words,
    }


def run(host: str | None = None, port: int | None = None) -> None:
    s = state()
    host = host or str(s.settings.server.get("host") or "127.0.0.1")
    port = int(port or s.settings.server.get("port") or 8765)
    if not media.has_ffmpeg():
        print("[warn] ffmpeg not found. Run: pip install -r requirements.txt")
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    print("")
    print("  LowPoly Continuum")
    print(f"  http://{host}:{port}")
    print("  Ctrl+C to stop")
    print("")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping…")
    finally:
        server.server_close()


def main() -> None:
    run()


if __name__ == "__main__":
    main()
