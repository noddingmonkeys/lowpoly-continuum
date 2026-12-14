from __future__ import annotations

import copy
import threading
from pathlib import Path
from typing import Any

from .util import estimate_tokens, read_json, utc_now, write_json

EMPTY_USAGE: dict[str, Any] = {
    "tokens_estimated": 0,
    "tts_characters": 0,
    "tts_seconds": 0.0,
    "video_seconds": 0.0,
    "video_frames": 0,
    "lipsync_seconds": 0.0,
    "compute_units": 0.0,
    "gpu_seconds": 0.0,
    "runs": 0,
    "by_model": {},
    "updated_at": None,
}


def new_usage() -> dict[str, Any]:
    return copy.deepcopy(EMPTY_USAGE)


def _bucket(usage: dict[str, Any], key: str) -> dict[str, Any]:
    models = usage.setdefault("by_model", {})
    if key not in models:
        models[key] = {
            "tokens_estimated": 0,
            "tts_characters": 0,
            "tts_seconds": 0.0,
            "video_seconds": 0.0,
            "video_frames": 0,
            "lipsync_seconds": 0.0,
            "compute_units": 0.0,
            "gpu_seconds": 0.0,
            "requests": 0,
        }
    return models[key]


def _add(usage: dict[str, Any], key: str | None, values: dict[str, float]) -> None:
    targets = [usage]
    if key:
        targets.append(_bucket(usage, key))
    for target in targets:
        for field, amount in values.items():
            target[field] = round(float(target.get(field, 0)) + float(amount), 4)
    usage["updated_at"] = utc_now()


class UsageTracker:
    """Aggregates project usage and a global, persisted counter.

    Local diffusion models do not consume API tokens. The counter therefore shows
    token-equivalents for text plus real compute units (audio seconds, video
    seconds/frames, wall-clock generation time). A model can define a quota in
    models.json; when it is exhausted the orchestrator falls back to the next
    available model (OpenCode-style free model pool).
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data = read_json(path, None) or {}
        base = new_usage()
        base.update(self._data if isinstance(self._data, dict) else {})
        self._data = base

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def add_tokens(self, project_usage: dict[str, Any], text: str, model_key: str = "text:script") -> int:
        tokens = estimate_tokens(text)
        self._record(project_usage, {"tokens_estimated": tokens}, model_key)
        return tokens

    def add_tts(self, project_usage: dict[str, Any], model_key: str, chars: int, seconds: float) -> None:
        units = chars / 100.0 + seconds * 0.5
        self._record(
            project_usage,
            {
                "tts_characters": chars,
                "tts_seconds": seconds,
                "compute_units": units,
                "gpu_seconds": 0.0,
                "requests": 1,
            },
            model_key,
        )

    def add_video(
        self,
        project_usage: dict[str, Any],
        model_key: str,
        seconds: float,
        frames: int,
        wall_seconds: float,
        retries: int = 0,
    ) -> None:
        # 12 compute units per second of video, extra for retries.
        units = seconds * 12.0 + max(0, retries) * 6.0 + wall_seconds * 0.25
        self._record(
            project_usage,
            {
                "video_seconds": seconds,
                "video_frames": frames,
                "compute_units": units,
                "gpu_seconds": wall_seconds,
                "requests": 1 + max(0, retries),
            },
            model_key,
        )

    def add_lipsync(self, project_usage: dict[str, Any], model_key: str, seconds: float, wall_seconds: float) -> None:
        units = seconds * 8.0 + wall_seconds * 0.2
        self._record(
            project_usage,
            {
                "lipsync_seconds": seconds,
                "compute_units": units,
                "gpu_seconds": wall_seconds,
                "requests": 1,
            },
            model_key,
        )

    def add_run(self, project_usage: dict[str, Any]) -> None:
        self._record(project_usage, {"runs": 1}, None)

    def _record(self, project_usage: dict[str, Any], values: dict[str, float], model_key: str | None) -> None:
        _add(project_usage, model_key, values)
        with self._lock:
            _add(self._data, model_key, values)
            write_json(self.path, self._data)

    def model_used(self, model_key: str) -> float:
        """Total requests recorded for a model key (used for quota checks)."""
        with self._lock:
            bucket = (self._data.get("by_model") or {}).get(model_key) or {}
            return float(bucket.get("requests", 0))
