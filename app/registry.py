from __future__ import annotations

import importlib.util
import json
import time
import urllib.request
from pathlib import Path
from typing import Any

from . import endpoints as endpoint_pool
from . import media
from .config import Settings
from .usage import UsageTracker
from .util import read_json


class ModelRegistry:
    def __init__(self, settings: Settings, usage: UsageTracker) -> None:
        self.settings = settings
        self.usage = usage
        self._cache: dict[str, Any] = {}
        self._cache_at = 0.0
        self._data = self._load()

    def _load(self) -> dict[str, list[dict[str, Any]]]:
        path = self.settings.root / "models.json"
        data = read_json(path, None)
        if not isinstance(data, dict):
            data = {}
        out: dict[str, list[dict[str, Any]]] = {"video": [], "tts": [], "lipsync": []}
        for kind in out:
            for raw in data.get(kind, []):
                if isinstance(raw, dict) and raw.get("id"):
                    model = dict(raw)
                    model["kind"] = kind
                    model["key"] = f"{kind}:{model['id']}"
                    out[kind].append(model)
        return out

    def reload(self) -> None:
        self._data = self._load()
        self._cache.clear()

    def model(self, kind: str, model_id: str) -> dict[str, Any] | None:
        for item in self._data.get(kind, []):
            if item.get("id") == model_id:
                return item
        return None

    def _reachable(self, url: str, path: str = "/system_stats", timeout: float = 0.6) -> bool:
        try:
            with urllib.request.urlopen((url.rstrip("/") + path), timeout=timeout) as resp:
                return 200 <= getattr(resp, "status", 200) < 500
        except Exception:
            return False

    def availability(self, model: dict[str, Any], force: bool = False) -> tuple[bool, str]:
        key = model["key"]
        now = time.time()
        if not force and key in self._cache and now - self._cache_at < 8:
            return self._cache[key]
        kind, mid = model["kind"], model["id"]
        available = False
        detail = ""
        try:
            if kind == "video":
                if mid == "procedural":
                    available = media.has_ffmpeg()
                    detail = "Bundled renderer ready." if available else "Install requirements (ffmpeg)."
                elif mid == "comfyui":
                    rows = [row for row in endpoint_pool.normalized(self.settings) if row["enabled"]]
                    checks = endpoint_pool.online_map([row["url"] for row in rows], timeout=0.9)
                    ready = []
                    online = []
                    for row in rows:
                        if not checks.get(row["url"]):
                            continue
                        online.append(row)
                        wf = endpoint_pool.workflow_path(self.settings, row)
                        if wf and wf.is_file():
                            ready.append(row)
                    if ready:
                        available = True
                        active = endpoint_pool.active_id(self.settings)
                        chosen = next((row for row in ready if row["id"] == active), ready[0])
                        detail = (
                            f"{len(ready)} GPU endpoint(s) online · using {chosen['label']}."
                        )
                    elif online:
                        detail = "GPU tunnel online, but the ComfyUI workflow template is missing."
                    elif rows:
                        detail = "No remote GPU online. Add a Colab/Kaggle tunnel in Settings → Remote GPUs."
                    else:
                        detail = "No GPU endpoints configured."
                elif mid == "command":
                    available = bool(self.settings.models.get("video_command"))
                    detail = "Custom command configured." if available else "Set models.video_command in config.json."
            elif kind == "tts":
                if mid == "kokoro":
                    onnx_raw = (self.settings.models.get("kokoro_onnx") or "models/kokoro/kokoro-v1.0.onnx").strip()
                    voices_raw = (self.settings.models.get("kokoro_voices") or "models/kokoro/voices-v1.0.bin").strip()
                    onnx_path = Path(onnx_raw)
                    voices_path = Path(voices_raw)
                    if not onnx_path.is_absolute():
                        onnx_path = self.settings.root / onnx_path
                    if not voices_path.is_absolute():
                        voices_path = self.settings.root / voices_path
                    installed = importlib.util.find_spec("kokoro_onnx") is not None
                    files = onnx_path.is_file() and voices_path.is_file()
                    available = bool(installed and files)
                    if available:
                        detail = "Kokoro ready (offline, CPU)."
                    elif not installed:
                        detail = "Kokoro package is not installed. Download this model."
                    else:
                        detail = "Kokoro model files are missing. Download this model."
                elif mid == "edge-tts":
                    available = importlib.util.find_spec("edge_tts") is not None
                    detail = (
                        "Edge neural voices ready (internet required)."
                        if available
                        else "Run: pip install edge-tts"
                    )
                elif mid == "command":
                    available = bool((self.settings.models.get("tts_command") or "").strip())
                    detail = "Custom TTS configured." if available else "Set models.tts_command in config.json."
                elif mid == "windows-sapi":
                    if __import__("os").name == "nt":
                        from .tts import list_windows_voices

                        voices = list_windows_voices()
                        available = bool(voices)
                        detail = f"{len(voices)} Windows voice(s) found." if available else "No Windows SAPI voices installed."
                    else:
                        detail = "Windows SAPI is only available on Windows."
                elif mid == "piper":
                    model_raw = (self.settings.models.get("piper_model") or "").strip()
                    model_path = Path(model_raw)
                    if model_raw and not model_path.is_absolute():
                        model_path = self.settings.root / model_path
                    has_python = (
                        importlib.util.find_spec("piper_tts") is not None
                        or importlib.util.find_spec("piper") is not None
                    )
                    has_model = bool(model_raw) and model_path.is_file()
                    available = bool(has_model and has_python)
                    if available:
                        detail = "Piper ready (offline, CPU)."
                    elif not has_model:
                        detail = "Download the Piper model (about 90 MB)."
                    else:
                        detail = "Run: pip install piper-tts"
            elif kind == "lipsync":
                if mid == "wav2lip":
                    d_raw = (self.settings.models.get("wav2lip_dir") or "").strip()
                    ckpt_raw = (self.settings.models.get("wav2lip_checkpoint") or "").strip()
                    available = bool(
                        d_raw and ckpt_raw and (Path(d_raw) / "inference.py").exists() and Path(ckpt_raw).exists()
                    )
                    detail = "Wav2Lip configured." if available else "Set models.wav2lip_dir and models.wav2lip_checkpoint."
                elif mid == "command":
                    available = bool(self.settings.models.get("lipsync_command"))
                    detail = "Custom lip-sync command configured." if available else "Set models.lipsync_command."
                elif mid == "procedural":
                    available = media.has_ffmpeg()
                    detail = "Bundled demo lip-sync." if available else "Install requirements (ffmpeg)."
                elif mid == "mux":
                    available = media.has_ffmpeg()
                    detail = "Audio-only fallback ready." if available else "Install requirements (ffmpeg)."
        except Exception as exc:  # noqa: BLE001
            available = False
            detail = f"Availability check failed: {exc}"
        result = (available, detail)
        self._cache[key] = result
        self._cache_at = now
        return result

    def invalidate(self) -> None:
        self._cache.clear()
        self._cache_at = 0.0

    def quota_state(self, model: dict[str, Any]) -> dict[str, Any] | None:
        quota = model.get("quota")
        if not isinstance(quota, dict):
            return None
        field = str(quota.get("field") or "requests")
        try:
            limit = float(quota.get("limit") or 0)
        except (TypeError, ValueError):
            return None
        bucket = (self.usage.snapshot().get("by_model") or {}).get(model["key"]) or {}
        used = float(bucket.get(field, 0) or 0)
        return {
            "field": field,
            "limit": limit,
            "used": round(used, 2),
            "remaining": round(max(0.0, limit - used), 2),
            "exhausted": used >= limit,
        }

    def public(self, force: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for kind, models in self._data.items():
            rows = []
            for model in models:
                available, detail = self.availability(model, force=force)
                row = dict(model)
                row["available"] = available
                row["detail"] = detail
                row["quota_state"] = self.quota_state(model)
                rows.append(row)
            rows.sort(key=lambda r: (int(r.get("auto_order", 999)), r.get("label", "")))
            out[kind] = rows
        return out

    def resolve(self, kind: str, requested: str | None) -> tuple[dict[str, Any], list[str]]:
        """Pick the requested model, or fall back to the next available one."""
        warnings: list[str] = []
        models = self._data.get(kind, [])
        if not models:
            raise RuntimeError(f"No {kind} models configured in models.json")
        if requested and requested not in ("auto", ""):
            wanted = self.model(kind, requested)
            if wanted:
                available, detail = self.availability(wanted)
                quota = self.quota_state(wanted)
                if available and not (quota and quota.get("exhausted")):
                    return wanted, warnings
                warnings.append(f"{wanted['label']} unavailable/full ({detail}); falling back.")
            else:
                warnings.append(f"Unknown {kind} model '{requested}'; falling back.")
        for model in sorted(models, key=lambda m: int(m.get("auto_order", 999))):
            available, _ = self.availability(model)
            quota = self.quota_state(model)
            if available and not (quota and quota.get("exhausted")):
                return model, warnings
        raise RuntimeError(f"No available {kind} model. Check Settings → Models or models.json.")
