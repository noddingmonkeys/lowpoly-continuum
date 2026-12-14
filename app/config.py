"""Configuration loading for LowPoly Continuum.

Everything is local-first. Paths are resolved relative to the repository root so
the app can be launched from any working directory.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


DEFAULTS: dict[str, Any] = {
    "server": {"host": "127.0.0.1", "port": 8765},
    "paths": {
        "projects": "projects",
        "models": "models",
        "workflows": "workflows",
    },
    "render": {
        "target_min": 23.0,
        "target_max": 30.0,
        "target_default": 26.0,
        "tail_seconds": 0.35,
        "min_segment_seconds": 2.0,
        "hold_seconds": 3.0,
        "continuity_threshold": 0.86,
        "max_retries": 1,
    },
    "hardware": {
        "profile": "auto",
        "vram_gb": None,
        "quality": "balanced",
        "aspect": "16:9",
        "low_vram": True,
        "fps": None,
        "width": None,
        "height": None,
        "segment_seconds": None,
        "max_segment_seconds": None,
    },
    "review": {
        "voice": True,
        "segments": True,
        "timeout_seconds": 0,
    },
    "models": {
        "video_default": "auto",
        "tts_default": "auto",
        "lipsync_default": "auto",
        "comfyui_url": "http://127.0.0.1:8188",
        "comfyui_endpoints": [],
        "comfyui_active": "auto",
        "comfyui_workflow": "workflows/ltx_i2v_api.template.json",
        "comfyui_timeout": 1800,
        "video_command": "",
        "kokoro_onnx": "models/kokoro/kokoro-v1.0.onnx",
        "kokoro_voices": "models/kokoro/voices-v1.0.bin",
        "tts_command": "",
        "piper_bin": "",
        "piper_model": "",
        "wav2lip_dir": "",
        "wav2lip_checkpoint": "",
        "lipsync_command": "",
    },
    "style": {
        # Empty by default on purpose. The app never injects a look or medium:
        # whatever the user writes here (or in the script) is what gets sent.
        "positive": "",
        "negative": "",
    },
}


@dataclass
class Settings:
    raw: dict[str, Any] = field(default_factory=lambda: json.loads(json.dumps(DEFAULTS)))
    root: Path = ROOT

    @property
    def server(self) -> dict[str, Any]:
        return self.raw["server"]

    @property
    def render(self) -> dict[str, Any]:
        return self.raw["render"]

    @property
    def models(self) -> dict[str, Any]:
        return self.raw["models"]

    @property
    def style(self) -> dict[str, Any]:
        return self.raw["style"]

    @property
    def hardware(self) -> dict[str, Any]:
        return self.raw["hardware"]

    @property
    def review(self) -> dict[str, Any]:
        return self.raw["review"]

    def save(self) -> None:
        """Persist the user-editable parts of the settings."""
        config_file = self.root / "config.json"
        payload = {
            "server": self.raw["server"],
            "paths": self.raw["paths"],
            "render": self.raw["render"],
            "hardware": self.raw["hardware"],
            "review": self.raw["review"],
            "models": self.raw["models"],
            "style": self.raw["style"],
        }
        config_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def path(self, key: str) -> Path:
        value = self.raw["paths"][key]
        p = Path(value)
        return p if p.is_absolute() else (self.root / p)

    @property
    def projects_dir(self) -> Path:
        return self.path("projects")

    @property
    def models_dir(self) -> Path:
        return self.path("models")

    @property
    def workflows_dir(self) -> Path:
        return self.path("workflows")

    def ensure_dirs(self) -> None:
        for p in (self.projects_dir, self.models_dir, self.workflows_dir):
            p.mkdir(parents=True, exist_ok=True)


def load_settings() -> Settings:
    data = json.loads(json.dumps(DEFAULTS))
    config_file = ROOT / "config.json"
    if config_file.exists():
        try:
            user = json.loads(config_file.read_text(encoding="utf-8"))
            if isinstance(user, dict):
                data = _deep_merge(data, user)
        except Exception as exc:  # noqa: BLE001 - keep the server bootable
            print(f"[config] Could not read config.json: {exc}")
    # A few useful environment overrides for CI / advanced users.
    env_map = {
        "LPC_HOST": ("server", "host"),
        "LPC_PORT": ("server", "port"),
        "LPC_COMFYUI_URL": ("models", "comfyui_url"),
        "LPC_COMFYUI_WORKFLOW": ("models", "comfyui_workflow"),
        "LPC_VIDEO_COMMAND": ("models", "video_command"),
        "LPC_PIPER_BIN": ("models", "piper_bin"),
        "LPC_PIPER_MODEL": ("models", "piper_model"),
        "LPC_WAV2LIP_DIR": ("models", "wav2lip_dir"),
        "LPC_WAV2LIP_CHECKPOINT": ("models", "wav2lip_checkpoint"),
        "LPC_LIPSYNC_COMMAND": ("models", "lipsync_command"),
    }
    for env, (section, key) in env_map.items():
        if env in os.environ and os.environ[env] != "":
            data[section][key] = os.environ[env]
    if "LPC_PORT" in os.environ:
        try:
            data["server"]["port"] = int(os.environ["LPC_PORT"])
        except ValueError:
            pass
    settings = Settings(raw=data)
    settings.ensure_dirs()
    return settings
