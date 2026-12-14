from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from .. import demo, media
from ..util import NO_WINDOW, run_cmd


def apply(model: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    model_id = model["id"]
    base = Path(ctx["base"])
    audio = Path(ctx["audio"])
    out = Path(ctx["out"])
    out.parent.mkdir(parents=True, exist_ok=True)
    if not base.exists():
        raise RuntimeError(f"Base video is missing: {base}")
    if not audio.exists():
        raise RuntimeError(f"Audio is missing: {audio}")
    if model_id == "mux":
        media.mux_audio(base, audio, out)
        return {"model": model["label"], "mode": "mux"}
    if model_id == "procedural":
        tmp = out.with_name(out.stem + ".silent.mp4")
        demo.render_segment(
            tmp,
            reference=ctx.get("reference"),
            audio=audio,
            start_time=float(ctx.get("start_time", 0.0)),
            duration=float(ctx["seconds"]),
            width=int(ctx["width"]),
            height=int(ctx["height"]),
            fps=int(ctx["fps"]),
            character=ctx.get("character") or "MARA",
            seed=int(ctx["seed"]),
            mouth=True,
            detail=float(ctx.get("demo_detail", 1.0)),
            scene_seed=int(ctx.get("scene_seed", ctx["seed"])),
        )
        media.mux_audio(tmp, audio, out)
        tmp.unlink(missing_ok=True)
        return {"model": model["label"], "mode": "procedural-mouth"}
    if model_id == "wav2lip":
        settings = ctx["settings"]
        wav2lip_dir = Path(settings.models.get("wav2lip_dir") or "")
        inference = wav2lip_dir / "inference.py"
        checkpoint = Path(settings.models.get("wav2lip_checkpoint") or "")
        if not inference.exists():
            raise RuntimeError(f"Wav2Lip inference.py not found at {inference}")
        if not checkpoint.exists():
            raise RuntimeError(f"Wav2Lip checkpoint not found at {checkpoint}")
        tmp = out.with_name(out.stem + ".wav2lip.mp4")
        cmd = [
            sys.executable,
            str(inference),
            "--checkpoint_path",
            str(checkpoint),
            "--face",
            str(base),
            "--audio",
            str(audio),
            "--outfile",
            str(tmp),
            "--pads",
            "0",
            "10",
            "0",
            "0",
            "--resize_factor",
            "1",
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(wav2lip_dir),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=float(ctx.get("lipsync_timeout") or 1800),
            creationflags=NO_WINDOW if __import__("os").name == "nt" else 0,
        )
        if proc.returncode != 0 or not tmp.exists():
            raise RuntimeError("Wav2Lip failed:\n" + proc.stderr.decode("utf-8", "replace")[-2000:])
        media.mux_audio(tmp, audio, out)
        tmp.unlink(missing_ok=True)
        return {"model": model["label"], "mode": "wav2lip"}
    if model_id == "command":
        template = ctx["settings"].models.get("lipsync_command") or ""
        if not template:
            raise RuntimeError("No custom lip-sync command configured")
        cmd = (
            template.replace("{video}", str(base.resolve()))
            .replace("{audio}", str(audio.resolve()))
            .replace("{out}", str(out.resolve()))
        )
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(ctx["settings"].root),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=float(ctx.get("lipsync_timeout") or 1800),
            creationflags=NO_WINDOW if __import__("os").name == "nt" else 0,
        )
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError("Custom lip-sync command failed:\n" + proc.stderr.decode("utf-8", "replace")[-2000:])
        return {"model": model["label"], "mode": "command"}
    raise RuntimeError(f"Unsupported lip-sync model: {model_id}")
