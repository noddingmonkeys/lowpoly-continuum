from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .. import demo, endpoints
from ..util import NO_WINDOW
from . import comfyui


def _frames_for(seconds: float, fps: int) -> int:
    raw = max(2, int(round(seconds * fps)))
    # 8n+1 is accepted by LTX and is also 4n+1 for Wan.
    return max(9, ((raw - 1) // 8) * 8 + 1)


def generate(model: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    model_id = model["id"]
    out = Path(ctx["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    if model_id == "procedural":
        info = demo.render_segment(
            out,
            reference=ctx.get("reference"),
            audio=None,
            start_time=float(ctx.get("start_time", 0.0)),
            duration=float(ctx["seconds"]),
            width=int(ctx["width"]),
            height=int(ctx["height"]),
            fps=int(ctx["fps"]),
            character=ctx.get("character") or "MARA",
            seed=int(ctx["seed"]),
            mouth=False,
            detail=float(ctx.get("demo_detail", 1.0)),
            scene_seed=int(ctx.get("scene_seed", ctx["seed"])),
        )
        info["model"] = model["label"]
        return info
    if model_id == "comfyui":
        settings = ctx["settings"]
        fps = int(ctx["fps"])
        frames = _frames_for(float(ctx["seconds"]), fps)
        pool = endpoints.candidates(settings, usage=ctx.get("endpoint_usage"))
        if not pool:
            raise RuntimeError(
                "No remote GPU is available. Add a tunnel in Settings → Remote GPUs, "
                "or raise the weekly hour limit."
            )
        record: Callable[..., None] | None = ctx.get("record_endpoint")
        errors: list[str] = []
        for endpoint in pool:
            workflow = endpoints.workflow_path(settings, endpoint)
            if not workflow or not Path(workflow).is_file():
                errors.append(f"{endpoint['label']}: workflow template not found ({workflow})")
                continue
            started = time.monotonic()
            try:
                info = comfyui.generate(
                    base_url=endpoint["url"],
                    workflow_path=workflow,
                    reference_image=ctx["reference"],
                    prompt=ctx["prompt"],
                    negative=ctx.get("negative") or "",
                    width=int(ctx["width"]),
                    height=int(ctx["height"]),
                    frames=frames,
                    fps=fps,
                    seconds=float(ctx["seconds"]),
                    seed=int(ctx["seed"]),
                    timeout=float(settings.models.get("comfyui_timeout") or 1800),
                )
                meta = comfyui.download_output(info["history"], info["base_url"], out, fps)
                elapsed = time.monotonic() - started
                if record:
                    record(endpoint["id"], elapsed, float(ctx["seconds"]), "")
                meta["model"] = model["label"]
                meta["frames"] = frames
                meta["prompt_id"] = info["prompt_id"]
                meta["endpoint_id"] = endpoint["id"]
                meta["endpoint_label"] = endpoint["label"]
                meta["endpoint_url"] = endpoint["url"]
                meta["workflow_path"] = str(workflow)
                meta["failover_warnings"] = errors
                return meta
            except Exception as exc:  # noqa: BLE001 - try the next GPU
                elapsed = time.monotonic() - started
                message = str(exc).strip().replace("\n", " ")[:400]
                if record:
                    record(endpoint["id"], elapsed, float(ctx["seconds"]), message)
                errors.append(f"{endpoint['label']}: {message}")
        raise RuntimeError("All remote GPUs failed. " + " | ".join(errors[-6:]))
    if model_id == "command":
        template = ctx["settings"].models.get("video_command") or ""
        if not template:
            raise RuntimeError("No custom video command configured")
        fps = int(ctx["fps"])
        frames = _frames_for(float(ctx["seconds"]), fps)
        replacements = {
            "image": str(Path(ctx["reference"]).resolve()),
            "prompt": str(ctx["prompt"]).replace('"', "'"),
            "negative": str(ctx.get("negative") or "").replace('"', "'"),
            "out": str(out.resolve()),
            "seconds": f"{float(ctx['seconds']):.3f}",
            "frames": str(frames),
            "width": str(int(ctx["width"])),
            "height": str(int(ctx["height"])),
            "fps": str(fps),
            "seed": str(int(ctx["seed"])),
        }
        cmd = template
        for key, value in replacements.items():
            cmd = cmd.replace("{" + key + "}", value)
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(ctx["settings"].root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=float(ctx["settings"].models.get("comfyui_timeout") or 1800),
            creationflags=NO_WINDOW if __import__("os").name == "nt" else 0,
        )
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError(
                "Custom video command failed: "
                + proc.stderr.decode("utf-8", "replace")[-1500:]
            )
        return {"model": model["label"], "frames": frames, "seconds": float(ctx["seconds"]), "command": cmd}
    raise RuntimeError(f"Unsupported video model: {model_id}")
