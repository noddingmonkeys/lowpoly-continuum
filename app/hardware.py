"""GPU/VRAM profiles that scale the whole render pipeline.

The goal is not to benchmark the GPU. It is to pick a safe resolution, frame
rate, segment length and demo detail level so a 4 GB laptop can finish a run and
a 12 GB machine can produce a sharper result.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any

PROFILES: dict[str, dict[str, Any]] = {
    "potato": {
        "label": "Potato · 4 GB",
        "vram_gb": 4,
        "width": 512,
        "height": 288,
        "fps": 12,
        "segment_seconds": 4.0,
        "max_segment_seconds": 6.0,
        "quality": "low",
        "demo_scale": 0.85,
        "note": "Lowest safe preset. 512×288, short segments, 4 GB-class offload.",
    },
    "low": {
        "label": "Laptop · 6 GB",
        "vram_gb": 6,
        "width": 640,
        "height": 360,
        "fps": 16,
        "segment_seconds": 5.0,
        "max_segment_seconds": 7.0,
        "quality": "medium",
        "demo_scale": 1.0,
        "note": "Balanced for 6 GB laptop GPUs. 640×360 at 16 fps.",
    },
    "mid": {
        "label": "Mid · 8 GB",
        "vram_gb": 8,
        "width": 854,
        "height": 480,
        "fps": 20,
        "segment_seconds": 5.0,
        "max_segment_seconds": 8.0,
        "quality": "medium",
        "demo_scale": 1.15,
        "note": "Comfortable output. 854×480 at 20 fps.",
    },
    "high": {
        "label": "High · 12 GB",
        "vram_gb": 12,
        "width": 1280,
        "height": 720,
        "fps": 24,
        "segment_seconds": 6.0,
        "max_segment_seconds": 10.0,
        "quality": "high",
        "demo_scale": 1.35,
        "note": "720p, longer segments, more detail.",
    },
    "ultra": {
        "label": "Ultra · 16 GB+",
        "vram_gb": 16,
        "width": 1280,
        "height": 720,
        "fps": 24,
        "segment_seconds": 8.0,
        "max_segment_seconds": 12.0,
        "quality": "high",
        "demo_scale": 1.6,
        "note": "720p with longer, more stable segments.",
    },
}

ASPECTS = {
    "16:9": (16, 9),
    "4:3": (4, 3),
    "1:1": (1, 1),
    "9:16": (9, 16),
}

QUALITY_SCALE = {"low": 0.78, "balanced": 1.0, "high": 1.18}


def profile_for(vram_gb: float | None) -> str:
    if not vram_gb:
        return "low"
    if vram_gb < 5:
        return "potato"
    if vram_gb < 7:
        return "low"
    if vram_gb < 10:
        return "mid"
    if vram_gb < 14:
        return "high"
    return "ultra"


def _round8(value: float, minimum: int = 64) -> int:
    return max(minimum, int(round(value / 8.0)) * 8)


def _fit_aspect(width: int, height: int, aspect: str) -> tuple[int, int]:
    if aspect not in ASPECTS:
        return width, height
    aw, ah = ASPECTS[aspect]
    # Keep the longer side, derive the other from the aspect. Do not apply a
    # large minimum: clamping only one side would silently distort the frame.
    if aw >= ah:
        w = _round8(width)
        return w, _round8(w * ah / aw)
    h = _round8(height)
    return _round8(h * aw / ah), h


def effective_settings(hw: dict[str, Any] | None = None) -> dict[str, Any]:
    hw = hw or {}
    vram = hw.get("vram_gb")
    try:
        vram = float(vram) if vram is not None else None
    except (TypeError, ValueError):
        vram = None
    profile_id = hw.get("profile") or "auto"
    if profile_id == "auto" or profile_id not in PROFILES:
        profile_id = profile_for(vram)
    base = dict(PROFILES[profile_id])
    quality = hw.get("quality") if hw.get("quality") in QUALITY_SCALE else "balanced"
    scale = QUALITY_SCALE[quality]
    width = hw.get("width") or int(base["width"] * scale)
    height = hw.get("height") or int(base["height"] * scale)
    aspect = hw.get("aspect") or "16:9"
    width, height = _fit_aspect(int(width), int(height), aspect)
    fps = int(hw.get("fps") or base["fps"])
    segment = float(hw.get("segment_seconds") or base["segment_seconds"])
    max_segment = float(hw.get("max_segment_seconds") or base["max_segment_seconds"])
    out = {
        "profile": profile_id,
        "profile_label": base["label"],
        "vram_gb": vram if vram else base["vram_gb"],
        "width": width,
        "height": height,
        "aspect": aspect,
        "fps": max(8, min(30, fps)),
        "segment_seconds": max(2.0, min(max_segment, segment)),
        "max_segment_seconds": max(3.0, max_segment),
        "quality": quality,
        "demo_scale": float(base["demo_scale"]) * (0.9 + 0.1 * scale),
        "note": base["note"],
        "low_vram": bool(hw.get("low_vram", True)),
    }
    # Quality preset adjusts segment length a little: high quality = slightly shorter
    # segments are safer for continuity, but more segments. Keep it simple and stable.
    return out


def _run_quiet(cmd: list[str], timeout: float = 4.0) -> str:
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )
        return proc.stdout.decode("utf-8", "replace").strip()
    except Exception:
        return ""


def detect_gpu() -> dict[str, Any]:
    name = ""
    vram_mb = 0
    source = "none"
    smi = shutil.which("nvidia-smi")
    if smi:
        out = _run_quiet([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
        if out:
            line = out.splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                name = parts[0]
                try:
                    vram_mb = int(float(parts[1]))
                    source = "nvidia-smi"
                except ValueError:
                    pass
    if not vram_mb and os.name == "nt":
        # Windows fallback. Win32_VideoController.AdapterRAM is unreliable for >4 GB,
        # so treat it as a lower bound and prefer the profile selected by the user.
        ps = (
            "$g = Get-CimInstance Win32_VideoController | Sort-Object AdapterRAM -Descending | "
            "Select-Object -First 1; if ($g) { Write-Output ($g.Name + '|' + $g.AdapterRAM) }"
        )
        out = _run_quiet(["powershell", "-NoProfile", "-Command", ps], timeout=6.0)
        if out and "|" in out:
            name, raw = out.rsplit("|", 1)
            try:
                vram_mb = int(int(raw) / (1024 * 1024))
                source = "windows-cim"
            except ValueError:
                pass
    vram_gb = round(vram_mb / 1024.0, 1) if vram_mb else None
    return {
        "name": name or "Unknown GPU",
        "vram_gb": vram_gb,
        "source": source,
        "detected_profile": profile_for(vram_gb) if vram_gb else None,
        "warning": (
            "VRAM could not be detected. Pick a preset manually in Settings."
            if not vram_gb
            else ("Windows reports a possibly capped VRAM value; verify the preset." if source == "windows-cim" else "")
        ),
    }


def public_profiles() -> list[dict[str, Any]]:
    return [
        {
            "id": pid,
            "label": p["label"],
            "vram_gb": p["vram_gb"],
            "width": p["width"],
            "height": p["height"],
            "fps": p["fps"],
            "segment_seconds": p["segment_seconds"],
            "note": p["note"],
        }
        for pid, p in PROFILES.items()
    ]


def sanitize_hardware(data: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(data or {})
    out: dict[str, Any] = {
        "profile": str(data.get("profile") or "auto"),
        "quality": str(data.get("quality") or "balanced"),
        "aspect": str(data.get("aspect") or "16:9"),
        "low_vram": bool(data.get("low_vram", True)),
    }
    if out["profile"] not in {*PROFILES.keys(), "auto"}:
        out["profile"] = "auto"
    if out["quality"] not in QUALITY_SCALE:
        out["quality"] = "balanced"
    if out["aspect"] not in ASPECTS:
        out["aspect"] = "16:9"
    for key in ("vram_gb", "width", "height", "fps", "segment_seconds", "max_segment_seconds"):
        if data.get(key) not in (None, "", "auto"):
            try:
                out[key] = float(data[key])
            except (TypeError, ValueError):
                pass
    return out
