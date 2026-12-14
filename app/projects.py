from __future__ import annotations

import base64
import copy
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from . import demo, hardware, media
from .config import Settings
from .scriptparse import parse_script
from .usage import new_usage
from .util import estimate_tokens, read_json, slugify, utc_now, write_json


def _initial_steps() -> list[dict[str, Any]]:
    return [
        {"id": "plan", "label": "Plan & continuity map", "status": "pending", "detail": "", "progress": 0},
        {"id": "voice", "label": "Voice & timing", "status": "pending", "detail": "", "progress": 0},
        {"id": "render", "label": "Continuation render", "status": "pending", "detail": "", "progress": 0},
        {"id": "stitch", "label": "Stitch segments", "status": "pending", "detail": "", "progress": 0},
        {"id": "export", "label": "QA & export", "status": "pending", "detail": "", "progress": 0},
    ]


class ProjectManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.projects_dir
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def project_dir(self, project_id: str) -> Path:
        return self.root / project_id

    def path(self, project_id: str, rel: str) -> Path:
        p = (self.project_dir(project_id) / rel).resolve()
        root = self.project_dir(project_id).resolve()
        if root not in p.parents and p != root:
            raise ValueError("Path escapes project directory")
        return p

    def save(self, project: dict[str, Any]) -> None:
        project["updated_at"] = utc_now()
        with self._lock:
            write_json(self.project_dir(project["id"]) / "project.json", project)

    def get(self, project_id: str) -> dict[str, Any]:
        path = self.project_dir(project_id) / "project.json"
        data = read_json(path, None)
        if not isinstance(data, dict):
            raise KeyError(f"Project not found: {project_id}")
        return data

    def list(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for path in sorted(self.root.glob("*/project.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            data = read_json(path, None)
            if not isinstance(data, dict):
                continue
            rows.append(
                {
                    "id": data.get("id"),
                    "name": data.get("name"),
                    "status": data.get("status"),
                    "created_at": data.get("created_at"),
                    "updated_at": data.get("updated_at"),
                    "duration": (data.get("final") or {}).get("duration") or sum(s.get("duration", 0) for s in data.get("segments", [])),
                    "thumbnail": (data.get("final") or {}).get("thumbnail"),
                }
            )
        return rows

    def create(self, payload: dict[str, Any]) -> dict[str, Any]:
        script = str(payload.get("script") or "").strip()
        parsed = parse_script(script)
        title = str(payload.get("name") or parsed["title"] or "Untitled Scene").strip()
        now = datetime.now()
        project_id = f"{now:%Y%m%d-%H%M%S}-{slugify(title)}"
        suffix = 1
        while self.project_dir(project_id).exists():
            suffix += 1
            project_id = f"{now:%Y%m%d-%H%M%S}-{slugify(title)}-{suffix}"
        pdir = self.project_dir(project_id)
        for sub in ("audio", "frames", "segments", "work", "final", "reference"):
            (pdir / sub).mkdir(parents=True, exist_ok=True)

        hw = hardware.sanitize_hardware(payload.get("hardware") or self.settings.hardware)
        eff = hardware.effective_settings(hw)
        config = {
            "script": script,
            "target_seconds": float(payload.get("target_seconds") or self.settings.render["target_default"]),
            "seed": int(payload.get("seed") or 42),
            "hardware": hw,
            "effective": eff,
            "video_model": str(payload.get("video_model") or self.settings.models.get("video_default") or "auto"),
            "tts_model": str(payload.get("tts_model") or self.settings.models.get("tts_default") or "auto"),
            "lipsync_model": str(payload.get("lipsync_model") or self.settings.models.get("lipsync_default") or "auto"),
            "review": {
                "voice": bool((payload.get("review") or {}).get("voice", self.settings.review.get("voice", True))),
                "segments": bool((payload.get("review") or {}).get("segments", self.settings.review.get("segments", True))),
            },
            "style": {
                # None means "fall back to settings"; an explicit empty string
                # means the user cleared the field and wants no style prefix.
                "positive": str(
                    payload["style_positive"]
                    if payload.get("style_positive") is not None
                    else self.settings.style["positive"]
                ),
                "negative": str(
                    payload["style_negative"]
                    if payload.get("style_negative") is not None
                    else self.settings.style["negative"]
                ),
                "scene": str(
                    payload["scene"] if payload.get("scene") is not None else parsed.get("style") or ""
                ),
            },
            "characters": parsed["characters"],
            "reference_image": None,
            "reference_source": None,
        }
        # Apply per-character voice overrides from the UI.
        overrides = payload.get("characters") or []
        if isinstance(overrides, list):
            by_name = {c.get("name"): c for c in overrides if isinstance(c, dict)}
            for char in config["characters"]:
                if char["name"] in by_name:
                    for key in ("voice", "rate", "pitch", "color"):
                        if key in by_name[char["name"]]:
                            char[key] = by_name[char["name"]][key]

        # Optional uploaded reference image as a data URL.
        ref_data = payload.get("reference_image")
        if isinstance(ref_data, str) and ref_data.startswith("data:image/"):
            try:
                header, b64 = ref_data.split(",", 1)
                raw = base64.b64decode(b64)
                ext = "png" if "png" in header else "jpg"
                ref_path = pdir / "reference" / f"upload.{ext}"
                ref_path.write_bytes(raw)
                config["reference_image"] = str(ref_path.relative_to(pdir)).replace("\\", "/")
                config["reference_source"] = "uploaded"
            except Exception:
                pass
        if not config["reference_image"]:
            try:
                ref_path = pdir / "reference" / "keyframe.png"
                demo.render_keyframe(
                    ref_path,
                    width=eff["width"],
                    height=eff["height"],
                    character=(config["characters"][0]["name"] if config["characters"] else "MARA"),
                    seed=int(config["seed"]),
                    detail=eff["demo_scale"],
                )
                config["reference_image"] = str(ref_path.relative_to(pdir)).replace("\\", "/")
                config["reference_source"] = "generated"
            except Exception:
                pass

        project: dict[str, Any] = {
            "id": project_id,
            "name": title,
            "created_at": utc_now(),
            "updated_at": utc_now(),
            "status": "draft",
            "stage": "draft",
            "config": config,
            "characters": config["characters"],
            "segments": [],
            "steps": _initial_steps(),
            "logs": [],
            "review": None,
            "usage": new_usage(),
            "qa": {},
            "final": {},
            "error": None,
        }
        project["usage"]["tokens_estimated"] = estimate_tokens(script) + estimate_tokens(json_text(config))
        self.save(project)
        return project

    def update(self, project_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        project = self.get(project_id)
        for key, value in patch.items():
            if key in {"config", "review"} and isinstance(value, dict):
                project[key] = {**(project.get(key) or {}), **value}
            elif key not in {"id", "created_at"}:
                project[key] = value
        if "script" in (patch.get("config") or {}):
            parsed = parse_script(patch["config"]["script"])
            existing = {c.get("name"): c for c in project.get("characters", [])}
            merged = []
            for char in parsed["characters"]:
                old = existing.get(char["name"])
                if old:
                    char = {
                        **char,
                        "voice": old.get("voice", char.get("voice", "")),
                        "rate": old.get("rate", 0),
                        "pitch": old.get("pitch", 0),
                        "color": old.get("color") or char.get("color"),
                    }
                merged.append(char)
            project["config"]["characters"] = merged
            project["characters"] = merged
            if parsed["title"] and project.get("name") in {"Untitled Scene", ""}:
                project["name"] = parsed["title"]
        if "hardware" in (patch.get("config") or {}):
            hw = hardware.sanitize_hardware(patch["config"]["hardware"])
            project["config"]["hardware"] = hw
            project["config"]["effective"] = hardware.effective_settings(hw)
        self.save(project)
        return project


def json_text(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


def public_summary(project: dict[str, Any]) -> dict[str, Any]:
    data = copy.deepcopy(project)
    # Keep payloads small; full logs/segments are available from the project endpoint.
    data.pop("logs", None)
    return data
