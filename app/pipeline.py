from __future__ import annotations

import json
import shutil
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from . import demo, hardware, media
from .adapters import lipsync as lipsync_adapter
from .adapters import video as video_adapter
from .config import Settings
from .projects import ProjectManager
from .registry import ModelRegistry
from .scriptparse import estimate_speech_seconds, parse_script, split_dialogue
from .tts import synthesize
from .usage import UsageTracker, new_usage
from .util import Timer, short, utc_now


class Cancelled(Exception):
    pass


class PipelineRunner:
    def __init__(
        self,
        project: dict[str, Any],
        *,
        manager: ProjectManager,
        registry: ModelRegistry,
        usage: UsageTracker,
        settings: Settings,
    ) -> None:
        self.project = project
        self.manager = manager
        self.registry = registry
        self.usage = usage
        self.settings = settings
        self.lock = threading.RLock()
        self.gate = threading.Condition(self.lock)
        self.cancel_event = threading.Event()
        self.pending_action: tuple[str, dict[str, Any]] | None = None
        self.current_step = ""
        self.thread = threading.Thread(target=self._run_wrapper, name=f"pipeline-{project['id']}", daemon=True)

    # ------------------------------------------------------------------ state
    def _save(self) -> None:
        self.project["updated_at"] = utc_now()
        self.manager.save(self.project)

    def log(self, message: str, level: str = "info", segment: int | None = None) -> None:
        with self.lock:
            entry = {"t": utc_now(), "level": level, "message": message}
            if segment is not None:
                entry["segment"] = segment
            self.project.setdefault("logs", []).append(entry)
            self.project["logs"] = self.project["logs"][-1200:]
            self._save()
        print(f"[{self.project['id']}][{level}] {message}")

    def _set_step(self, step_id: str, status: str, detail: str | None = None, progress: float | None = None) -> None:
        with self.lock:
            self.current_step = step_id
            for step in self.project.get("steps", []):
                if step["id"] == step_id:
                    step["status"] = status
                    if status == "running" and not step.get("started_at"):
                        step["started_at"] = utc_now()
                    if status in {"done", "failed", "skipped"}:
                        step["ended_at"] = utc_now()
                    if detail is not None:
                        step["detail"] = detail
                    if progress is not None:
                        step["progress"] = max(0, min(100, round(progress, 1)))
                    self.project["stage"] = step_id
            self._save()

    def _status(self, status: str, error: str | None = None) -> None:
        with self.lock:
            self.project["status"] = status
            if error is not None:
                self.project["error"] = error
            self._save()

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()

    # ------------------------------------------------------------------ review
    def wait_review(
        self,
        stage: str,
        *,
        message: str,
        segment: int | None = None,
        allow_approve: bool = True,
    ) -> tuple[str, dict[str, Any]]:
        with self.gate:
            self.project["status"] = "waiting_review"
            self.project["review"] = {
                "stage": stage,
                "segment": segment,
                "message": message,
                "allow_approve": allow_approve,
                "since": utc_now(),
            }
            self.log(f"Paused for {stage} review: {message}", "review", segment)
            while self.pending_action is None:
                if self.cancel_event.is_set():
                    self.project["status"] = "running"
                    self.project["review"] = None
                    self._save()
                    raise Cancelled()
                self.gate.wait(timeout=1.0)
            action, overrides = self.pending_action
            self.pending_action = None
            self.project["review"] = None
            self.project["status"] = "running"
            self._save()
            self.log(f"Review action: {action}", "review", segment)
            return action, overrides

    def submit_review(self, action: str, overrides: dict[str, Any] | None = None) -> None:
        with self.gate:
            if not self.project.get("review"):
                raise RuntimeError("This project is not waiting for review")
            if action not in {"approve", "retry", "skip", "cancel"}:
                raise ValueError(f"Unknown review action: {action}")
            self.pending_action = (action, overrides or {})
            self.gate.notify_all()

    # ------------------------------------------------------------------ public API (live edits)
    def update_segment(self, index: int, patch: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            seg = self._segment(index)
            for key in ("prompt", "seed", "text", "status"):
                if key in patch:
                    seg[key] = patch[key]
            if "text" in patch:
                seg["prompt"] = self._visual_prompt(seg)
            self._save()
            return seg

    def update_character(self, name: str, patch: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            for char in self.project.get("characters", []):
                if char.get("name") == name:
                    for key in ("voice", "rate", "pitch", "color"):
                        if key in patch:
                            char[key] = patch[key]
                    for seg in self.project.get("segments", []):
                        if seg.get("character") == name:
                            seg["voice"] = char.get("voice", "")
                            seg["rate"] = char.get("rate", 0)
                            seg["pitch"] = char.get("pitch", 0)
                    self._save()
                    return char
            raise KeyError(f"Unknown character: {name}")

    def regenerate_voice(self, index: int, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        with self.lock:
            seg = self._segment(index)
            overrides = overrides or {}
            if "text" in overrides and overrides["text"].strip():
                seg["text"] = overrides["text"].strip()
                seg["prompt"] = self._visual_prompt(seg)
            if "voice" in overrides:
                seg["voice"] = overrides["voice"]
            if "rate" in overrides:
                seg["rate"] = int(overrides["rate"])
            if "pitch" in overrides:
                seg["pitch"] = int(overrides["pitch"])
            tts_model, _ = self.registry.resolve("tts", self.project["config"].get("tts_model"))
            self._synthesize_segment(seg, tts_model)
            self._save()
            return seg

    def retry_voice_all(self) -> None:
        with self.gate:
            if self.project.get("review") and self.project["review"].get("stage") == "voice":
                self.pending_action = ("retry", {})
                self.gate.notify_all()
            else:
                raise RuntimeError("Not waiting at the voice review")

    # ------------------------------------------------------------------ helpers
    def _segment(self, index: int) -> dict[str, Any]:
        segments = self.project.get("segments", [])
        for seg in segments:
            if int(seg.get("index", -1)) == int(index):
                return seg
        raise KeyError(f"Segment {index} not found")

    def _rel(self, path: str | Path | None) -> str | None:
        if not path:
            return None
        p = Path(path).resolve()
        try:
            return p.relative_to(self.manager.project_dir(self.project["id"])).as_posix()
        except ValueError:
            return None

    def _abs(self, rel: str | None) -> Path | None:
        if not rel:
            return None
        return self.manager.path(self.project["id"], rel)

    def _visual_prompt(self, seg: dict[str, Any]) -> str:
        cfg = self.project["config"]
        style = cfg["style"].get("positive", "")
        scene = cfg["style"].get("scene", "")
        char = seg.get("character") or "NARRATOR"
        if seg.get("is_hold"):
            action = "Hold the final composition. Subtle camera drift and idle breathing only. No dialogue."
        else:
            action = (
                f"{char} is speaking on camera, face and mouth clearly visible. "
                f"The performance matches this line: {short(seg.get('text', ''), 220)} "
                "Continuous single shot, restrained motion, stable framing, no cut."
            )
        parts = [style]
        if scene:
            parts.append(scene)
        parts.append(action)
        return ". ".join(p.strip(" .") for p in parts if p.strip()) + "."

    def _new_segment(self, *, index: int, character: str, text: str, is_hold: bool, duration: float) -> dict[str, Any]:
        char = next((c for c in self.project.get("characters", []) if c.get("name") == character), {})
        seg = {
            "index": index,
            "character": character,
            "text": text,
            "is_hold": is_hold,
            "duration": round(duration, 3),
            "status": "pending",
            "seed": int(self.project["config"].get("seed") or 42) + index * 17,
            "voice": char.get("voice", ""),
            "rate": char.get("rate", 0),
            "pitch": char.get("pitch", 0),
            "prompt": "",
            "audio": None,
            "base": None,
            "file": None,
            "last_frame": None,
            "thumbnail": None,
            "boundary_score": None,
            "luma": None,
            "warnings": [],
            "error": None,
            "substeps": {"voice": "pending", "video": "pending", "lipsync": "pending", "qa": "pending"},
        }
        seg["prompt"] = self._visual_prompt(seg)
        return seg

    def _sync_characters(self, parsed: dict[str, Any]) -> None:
        existing = {c.get("name"): c for c in self.project.get("characters", [])}
        merged = []
        for char in parsed.get("characters", []):
            if char["name"] in existing:
                old = existing[char["name"]]
                char = {**char, "voice": old.get("voice", char.get("voice", "")), "rate": old.get("rate", 0), "pitch": old.get("pitch", 0), "color": old.get("color", char.get("color"))}
            merged.append(char)
        self.project["characters"] = merged
        self.project["config"]["characters"] = merged

    # ------------------------------------------------------------------ pipeline
    def _run_wrapper(self) -> None:
        try:
            self.run()
        except BaseException as exc:  # noqa: BLE001 - never leave a project stuck in "running"
            with self.lock:
                self.project["status"] = "failed"
                self.project["error"] = f"{type(exc).__name__}: {exc}"
            try:
                self._save()
            except Exception:
                pass
        else:
            try:
                with self.lock:
                    self._save()
            except Exception:
                pass

    def start(self) -> None:
        self.thread.start()

    def run(self) -> None:
        try:
            self._status("running")
            self.log("Run started.")
            self._plan()
            self._voice()
            self._render()
            self._stitch()
            self._export()
            self._status("completed")
            self.log("Run completed successfully.", "success")
        except Cancelled:
            self._status("cancelled")
            self.log("Run cancelled.", "warning")
        except Exception as exc:  # noqa: BLE001
            detail = f"{type(exc).__name__}: {exc}"
            self.log(detail, "error")
            self.log(traceback.format_exc()[-3000:], "debug")
            if self.current_step:
                self._set_step(self.current_step, "failed", detail=str(exc)[:500], progress=0)
            self._status("failed", error=str(exc))

    # -- plan --------------------------------------------------------------
    def _plan(self) -> None:
        self._set_step("plan", "running", "Parsing script and building the continuity map", 5)
        cfg = self.project["config"]
        script = cfg.get("script") or ""
        parsed = parse_script(script)
        if not parsed.get("units"):
            raise RuntimeError("The script is empty. Add at least one line, e.g. 'MARA: We should go.'")
        self._sync_characters(parsed)
        # Count the text that passes through the planner. Even with local models
        # this keeps the usage dashboard meaningful and ready for LLM adapters.
        self.usage.add_tokens(self.project["usage"], script, "text:script")
        eff = hardware.effective_settings(cfg.get("hardware"))
        cfg["effective"] = eff
        self.project["effective"] = eff
        max_words = max(6, int(eff["max_segment_seconds"] * 2.3))
        units: list[dict[str, Any]] = []
        for unit in parsed["units"]:
            for chunk in split_dialogue(unit["text"], max_words=max_words):
                units.append({"character": unit["character"], "text": chunk, "estimated": estimate_speech_seconds(chunk)})
        segments = []
        for i, unit in enumerate(units):
            duration = max(eff["segment_seconds"], min(eff["max_segment_seconds"], unit["estimated"] + self.settings.render["tail_seconds"]))
            seg = self._new_segment(index=i, character=unit["character"], text=unit["text"], is_hold=False, duration=duration)
            segments.append(seg)
        self.project["segments"] = segments
        self.project["config"]["characters"] = self.project["characters"]
        self._save()
        self.log(
            f"Planned {len(segments)} dialogue segment(s). Target {cfg.get('target_seconds')}s; "
            f"render {eff['width']}×{eff['height']} @ {eff['fps']} fps on the {eff['profile_label']} profile.",
            "info",
        )
        self._set_step("plan", "done", f"{len(segments)} segments", 100)

    # -- voice -------------------------------------------------------------
    def _assign_default_voices(self, model_id: str) -> None:
        """Give every character a different default voice when possible.

        Voice IDs are stored on the character, so the choice is stable across
        retries and visible in the cast editor. Explicit user choices are never
        replaced.
        """
        if model_id == "kokoro":
            pool = [
                "kokoro:af_heart",
                "kokoro:bm_george",
                "kokoro:af_bella",
                "kokoro:bf_emma",
                "kokoro:am_michael",
                "kokoro:bm_lewis",
            ]
        elif model_id == "edge-tts":
            from .tts import EDGE_FEATURED

            pool = ["edge:" + name for name in EDGE_FEATURED]
        elif model_id == "windows-sapi":
            from .tts import list_windows_voices

            voices = list_windows_voices()
            female = [v["name"] for v in voices if str(v.get("gender", "")).lower().startswith("f")]
            male = [v["name"] for v in voices if str(v.get("gender", "")).lower().startswith("m")]
            pool = []
            while len(female) or len(male):
                if male:
                    pool.append(male.pop(0))
                if female:
                    pool.append(female.pop(0))
            pool = pool or [v["name"] for v in voices]
        else:
            return
        if not pool:
            return
        assigned = 0
        chars = self.project.get("characters", [])
        for i, char in enumerate(chars):
            if not (char.get("voice") or "").strip():
                char["voice"] = pool[i % len(pool)]
                assigned += 1
        by_name = {c.get("name"): c for c in chars}
        for seg in self.project.get("segments", []):
            if not (seg.get("voice") or "").strip() and not seg.get("is_hold"):
                char = by_name.get(seg.get("character")) or {}
                if char.get("voice"):
                    seg["voice"] = char["voice"]
        if assigned:
            self.project["config"]["characters"] = chars
            self.log(f"Assigned {assigned} distinct default voice(s) for this cast.")
            self._save()

    def _synthesize_segment(self, seg: dict[str, Any], tts_model: dict[str, Any]) -> None:
        pdir = self.manager.project_dir(self.project["id"])
        idx = int(seg["index"])
        raw = pdir / "audio" / f"seg{idx + 1:02d}_raw.wav"
        final = pdir / "audio" / f"seg{idx + 1:02d}.wav"
        if seg.get("is_hold") or not (seg.get("text") or "").strip():
            desired = float(seg.get("duration") or self.settings.render["hold_seconds"])
            media.make_silence(final, desired)
            seg["audio"] = self._rel(final)
            seg["duration"] = media.wav_duration(final)
            seg["substeps"]["voice"] = "done"
            return
        char = next((c for c in self.project.get("characters", []) if c.get("name") == seg.get("character")), {"name": seg.get("character")})
        overrides = {
            "voice": seg.get("voice") or char.get("voice") or "",
            "rate": seg.get("rate", char.get("rate", 0)),
            "pitch": seg.get("pitch", char.get("pitch", 0)),
        }
        meta = synthesize(
            seg.get("text", ""),
            raw,
            model_id=tts_model["id"],
            character=char,
            settings=self.settings.models,
            overrides=overrides,
        )
        tail = float(self.settings.render["tail_seconds"])
        raw_d = media.wav_duration(raw)
        if raw_d < float(self.settings.render["min_segment_seconds"]):
            tail = max(tail, float(self.settings.render["min_segment_seconds"]) - raw_d)
        media.pad_wav(raw, final, tail)
        raw.unlink(missing_ok=True)
        seg["audio"] = self._rel(final)
        seg["duration"] = media.wav_duration(final)
        seg["voice"] = meta.get("voice")
        seg["voice_meta"] = meta
        max_seg = float(self.project.get("effective", {}).get("max_segment_seconds") or 8)
        if seg["duration"] > max_seg * 1.15:
            seg["warnings"].append(f"Line is {seg['duration']:.1f}s, longer than the safe segment ({max_seg:.0f}s).")
        seg["substeps"]["voice"] = "done"
        self.usage.add_tts(self.project["usage"], f"tts:{tts_model['id']}", int(meta.get("characters") or len(seg.get("text", ""))), float(meta.get("seconds") or seg["duration"]))
        for w in meta.get("warnings") or []:
            seg["warnings"].append(w)

    def _voice(self) -> None:
        self._set_step("voice", "running", "Generating character voices", 5)
        tts_model, warnings = self.registry.resolve("tts", self.project["config"].get("tts_model"))
        self.project["config"]["resolved_tts"] = tts_model["id"]
        for w in warnings:
            self.log(w, "warning")
        self.log(f"Voice model: {tts_model['label']}.")
        self._assign_default_voices(tts_model["id"])
        while True:
            self._check_cancel()
            segments = self.project.get("segments", [])
            for i, seg in enumerate(segments):
                self._check_cancel()
                seg["status"] = "voice"
                self._set_step("voice", "running", f"Voice {i + 1}/{len(segments)} · {seg.get('character')}", 5 + 85 * (i / max(1, len(segments))))
                self._synthesize_segment(seg, tts_model)
                self._save()
            self._ensure_target()
            total = self._total_duration()
            self.log(f"Voice and timing ready: {total:.1f}s across {len(self.project['segments'])} segments.")
            if not self.project["config"].get("review", {}).get("voice"):
                break
            action, overrides = self.wait_review(
                "voice",
                message=f"{len(self.project['segments'])} line(s), {total:.1f}s total. Preview or regenerate voices, then approve to render.",
            )
            if action == "retry":
                self.log("Regenerating all voices with the current character settings.")
                continue
            if action == "cancel":
                raise Cancelled()
            break
        self._set_step("voice", "done", f"{self._total_duration():.1f}s total", 100)

    def _ensure_target(self) -> None:
        cfg = self.project["config"]
        target = float(cfg.get("target_seconds") or self.settings.render["target_default"])
        target = max(float(self.settings.render["target_min"]), min(float(self.settings.render["target_max"]), target))
        # Auto-holds are recomputed; dialogue segments are never removed.
        self.project["segments"] = [s for s in self.project.get("segments", []) if not s.get("is_hold")]
        total = self._total_duration()
        hold = float(self.settings.render["hold_seconds"])
        max_total = float(self.settings.render["target_max"])
        while total < target - 0.01:
            add = min(hold, max(2.0, target - total))
            if total + add > max_total + 0.6:
                break
            idx = len(self.project["segments"])
            char = self.project["characters"][0]["name"] if self.project.get("characters") else "MARA"
            seg = self._new_segment(index=idx, character=char, text="", is_hold=True, duration=add)
            pdir = self.manager.project_dir(self.project["id"])
            audio = pdir / "audio" / f"seg{idx + 1:02d}.wav"
            media.make_silence(audio, add)
            seg["audio"] = self._rel(audio)
            seg["duration"] = media.wav_duration(audio)
            seg["substeps"]["voice"] = "done"
            seg["status"] = "pending"
            self.project["segments"].append(seg)
            total += add
        for i, seg in enumerate(self.project["segments"]):
            seg["index"] = i
    def _total_duration(self) -> float:
        return round(sum(float(s.get("duration") or 0) for s in self.project.get("segments", [])), 3)

    # -- render ------------------------------------------------------------
    def _render(self) -> None:
        self._set_step("render", "running", "Rendering continuation segments", 2)
        cfg = self.project["config"]
        video_model, vw = self.registry.resolve("video", cfg.get("video_model"))
        lip_model, lw = self.registry.resolve("lipsync", cfg.get("lipsync_model"))
        for w in vw + lw:
            self.log(w, "warning")
        if video_model["id"] != "procedural" and lip_model["id"] == "procedural":
            fallback = self.registry.model("lipsync", "mux")
            self.log("Procedural lipsync only matches the procedural video model. Falling back to Wav2Lip if available, otherwise audio mux.", "warning")
            wav2lip = self.registry.model("lipsync", "wav2lip")
            lip_model = wav2lip if wav2lip and self.registry.availability(wav2lip)[0] else (fallback or lip_model)
        cfg["resolved_video"] = video_model["id"]
        cfg["resolved_lipsync"] = lip_model["id"]
        self.log(f"Video model: {video_model['label']} · Lip-sync: {lip_model['label']}.")
        eff = cfg.get("effective") or hardware.effective_settings(cfg.get("hardware"))
        reference = self._abs(cfg.get("reference_image"))
        regenerate_reference = (
            not reference
            or not Path(reference).exists()
            or (cfg.get("reference_image") and cfg.get("reference_source", "generated") == "generated")
        )
        if regenerate_reference:
            reference = self.manager.project_dir(self.project["id"]) / "reference" / "keyframe.png"
            reference.parent.mkdir(parents=True, exist_ok=True)
            demo.render_keyframe(
                reference,
                width=int(eff["width"]),
                height=int(eff["height"]),
                character=(self.project["segments"][0].get("character") if self.project.get("segments") else "MARA"),
                seed=int(cfg.get("seed") or 42),
                detail=float(eff["demo_scale"]),
            )
            cfg["reference_image"] = self._rel(reference)
            cfg["reference_source"] = "generated"
        segments = self.project.get("segments", [])
        for i, seg in enumerate(segments):
            self._check_cancel()
            self._set_step("render", "running", f"Segment {i + 1}/{len(segments)} · {seg.get('character')}", 2 + 94 * (i / max(1, len(segments))))
            seg["status"] = "rendering"
            self._save()
            self._render_one_with_review(seg, reference, video_model, lip_model, eff)
            last = self._abs(seg.get("last_frame"))
            if last and last.exists():
                reference = last
            else:
                self.log(f"Segment {i + 1} has no continuation frame; keeping the previous reference.", "warning", i)
        self._set_step("render", "done", f"{len(segments)} segments rendered", 100)

    def _render_one_with_review(self, seg, reference, video_model, lip_model, eff) -> None:
        while True:
            self._check_cancel()
            try:
                self._render_one(seg, reference, video_model, lip_model, eff)
                seg["status"] = "review" if self.project["config"].get("review", {}).get("segments") else "done"
                self._save()
                if seg["status"] != "review":
                    return
                action, overrides = self.wait_review(
                    "segment",
                    message=f"{seg.get('character')} · {seg.get('duration', 0):.1f}s. Preview the clip, edit the prompt/seed, or approve.",
                    segment=int(seg["index"]),
                )
                if action in {"approve", "skip"}:
                    seg["status"] = "done"
                    self._save()
                    return
                if action == "cancel":
                    raise Cancelled()
                if action == "retry":
                    for key in ("prompt", "seed", "text"):
                        if key in overrides:
                            seg[key] = overrides[key]
                    if "text" in overrides and overrides["text"].strip():
                        tts_model, _ = self.registry.resolve("tts", self.project["config"].get("tts_model"))
                        self._synthesize_segment(seg, tts_model)
                    seg["status"] = "rendering"
                    self._save()
                    continue
            except Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                seg["status"] = "failed"
                seg["error"] = f"{type(exc).__name__}: {exc}"
                seg["substeps"]["qa"] = "failed"
                self._save()
                self.log(f"Segment {int(seg['index']) + 1} failed: {exc}", "error", int(seg["index"]))
                if not self.project["config"].get("review", {}).get("segments"):
                    raise
                action, overrides = self.wait_review(
                    "segment",
                    message=f"Segment failed: {short(str(exc), 240)}. Fix and retry, or cancel.",
                    segment=int(seg["index"]),
                    allow_approve=False,
                )
                if action == "cancel":
                    raise Cancelled()
                if action == "retry":
                    for key in ("prompt", "seed", "text"):
                        if key in overrides:
                            seg[key] = overrides[key]
                    seg["error"] = None
                    seg["status"] = "rendering"
                    self._save()
                    continue

    def _render_one(self, seg: dict[str, Any], reference: Path, video_model: dict[str, Any], lip_model: dict[str, Any], eff: dict[str, Any]) -> None:
        pdir = self.manager.project_dir(self.project["id"])
        idx = int(seg["index"])
        base = pdir / "segments" / f"seg{idx + 1:02d}_base.mp4"
        final = pdir / "segments" / f"seg{idx + 1:02d}.mp4"
        last = pdir / "frames" / f"seg{idx + 1:02d}_last.png"
        thumb = pdir / "frames" / f"seg{idx + 1:02d}.jpg"
        audio = self._abs(seg.get("audio"))
        if not audio or not audio.exists():
            raise RuntimeError("Segment audio is missing")
        seg["substeps"]["video"] = "running"
        seg["substeps"]["lipsync"] = "pending"
        seg["substeps"]["qa"] = "pending"
        self._save()
        max_retries = int(self.settings.render.get("max_retries") or 0)
        attempt = 0
        warnings: list[str] = []
        while True:
            self._check_cancel()
            seed = int(seg.get("seed") or 42) + attempt * 7919
            timer = Timer()
            self.log(f"Generating segment {idx + 1} with {video_model['label']} (seed {seed}).", "info", idx)
            video_info = video_adapter.generate(
                video_model,
                {
                    "out": base,
                    "reference": reference,
                    "prompt": seg.get("prompt"),
                    "negative": self.project["config"]["style"].get("negative"),
                    "seconds": float(seg.get("duration") or 4),
                    "width": int(eff["width"]),
                    "height": int(eff["height"]),
                    "fps": int(eff["fps"]),
                    "seed": seed,
                    "character": seg.get("character"),
                    "start_time": sum(float(s.get("duration") or 0) for s in self.project["segments"][:idx]),
                    "demo_detail": eff["demo_scale"],
                    "scene_seed": int(self.project["config"].get("seed") or 42),
                    "settings": self.settings,
                    "workflow_path": str(self.settings.root / (self.settings.models.get("comfyui_workflow") or "")),
                    "endpoint_usage": self.usage.endpoint_summaries(),
                    "record_endpoint": lambda eid, secs, video_secs, error="": self.usage.add_endpoint(
                        eid, secs, video_seconds=video_secs, error=error
                    ),
                },
            )
            wall = timer.elapsed
            if video_info.get("endpoint_label"):
                self.log(f"Segment {idx + 1} rendered on {video_info['endpoint_label']}.", "info", idx)
            for warning in video_info.get("failover_warnings") or []:
                self.log(f"GPU failover: {warning}", "warning", idx)
            self.usage.add_video(
                self.project["usage"],
                f"video:{video_model['id']}",
                float(seg.get("duration") or 0),
                int(round(float(seg.get("duration") or 0) * int(eff["fps"]))),
                wall,
                retries=attempt,
            )
            seg["substeps"]["video"] = "done"
            # Continuity check against the first frame of the generated clip.
            first = pdir / "frames" / f"seg{idx + 1:02d}_first.png"
            score = None
            try:
                media.extract_frame(base, first, "first")
                score = media.frame_similarity(reference, first)
                seg["boundary_score"] = score
                if score < float(self.settings.render.get("continuity_threshold") or 0.86):
                    warnings.append(f"Boundary similarity {score:.2f} is below the continuity target.")
                    self.log(f"Segment {idx + 1} boundary score {score:.2f}; retrying if possible.", "warning", idx)
                    if attempt < max_retries:
                        attempt += 1
                        continue
            except Exception as exc:
                warnings.append(f"Boundary QA failed: {exc}")
            # Lip-sync / audio mux.
            seg["substeps"]["lipsync"] = "running"
            self._save()
            lt = Timer()
            try:
                lipsync_adapter.apply(
                    lip_model,
                    {
                        "base": base,
                        "audio": audio,
                        "out": final,
                        "reference": reference,
                        "start_time": sum(float(s.get("duration") or 0) for s in self.project["segments"][:idx]),
                        "seconds": float(seg.get("duration") or 4),
                        "width": int(eff["width"]),
                        "height": int(eff["height"]),
                        "fps": int(eff["fps"]),
                        "character": seg.get("character"),
                        "seed": seed,
                        "demo_detail": eff["demo_scale"],
                        "scene_seed": int(self.project["config"].get("seed") or 42),
                        "settings": self.settings,
                    },
                )
                seg["substeps"]["lipsync"] = "done"
            except Exception as exc:  # noqa: BLE001
                seg["substeps"]["lipsync"] = "failed"
                warnings.append(f"Lip-sync failed, muxed audio only: {exc}")
                self.log(f"Lip-sync failed on segment {idx + 1}; falling back to audio mux: {exc}", "warning", idx)
                media.mux_audio(base, audio, final)
            self.usage.add_lipsync(self.project["usage"], f"lipsync:{lip_model['id']}", float(seg.get("duration") or 0), lt.elapsed)
            # Final QA.
            seg["substeps"]["qa"] = "running"
            try:
                media.extract_frame(final, last, "last")
                media.make_thumbnail(final, thumb, "first")
                info = media.video_info(final)
                seg["luma"] = media.frame_luma(last)
                if info.get("duration") and abs(float(info["duration"]) - float(seg.get("duration") or 0)) > 0.45:
                    warnings.append(f"Rendered duration {info['duration']:.2f}s differs from planned {float(seg.get('duration') or 0):.2f}s.")
                if seg["luma"] is not None and float(seg["luma"]) < 8:
                    warnings.append("The final frame is very dark; check this segment.")
            except Exception as exc:
                warnings.append(f"Final QA failed: {exc}")
            seg["substeps"]["qa"] = "done"
            seg["base"] = self._rel(base)
            seg["file"] = self._rel(final)
            seg["last_frame"] = self._rel(last)
            seg["thumbnail"] = self._rel(thumb)
            seg["warnings"] = warnings
            seg["status"] = "review" if self.project["config"].get("review", {}).get("segments") else "done"
            self._save()
            return

    # -- stitch/export -----------------------------------------------------
    def _stitch(self) -> None:
        self._set_step("stitch", "running", "Concatenating segments", 5)
        files = [self._abs(s.get("file")) for s in self.project.get("segments", [])]
        missing = [str(f) for f in files if not f or not Path(f).exists()]
        if missing:
            raise RuntimeError("Cannot stitch; missing segment(s): " + ", ".join(missing[:4]))
        out = self.manager.project_dir(self.project["id"]) / "work" / "stitched.mp4"
        media.concat_videos([f for f in files if f], out, fps=int(self.project["config"].get("effective", {}).get("fps") or 24))
        self.project["stitched"] = self._rel(out)
        self._save()
        self._set_step("stitch", "done", f"{len(files)} segments", 100)

    def _export(self) -> None:
        self._set_step("export", "running", "Final QA and export", 10)
        pdir = self.manager.project_dir(self.project["id"])
        stitched = self._abs(self.project.get("stitched"))
        if not stitched or not stitched.exists():
            raise RuntimeError("Stitched video is missing")
        final = pdir / "final" / "final.mp4"
        shutil.copyfile(stitched, final)
        thumb = pdir / "final" / "thumbnail.jpg"
        media.make_thumbnail(final, thumb, "first")
        info = media.video_info(final)
        qa = {
            "duration": info.get("duration"),
            "width": info.get("width"),
            "height": info.get("height"),
            "fps": info.get("fps"),
            "segments": len(self.project.get("segments", [])),
            "warnings": [w for s in self.project.get("segments", []) for w in (s.get("warnings") or [])],
            "boundary_scores": [s.get("boundary_score") for s in self.project.get("segments", []) if s.get("boundary_score") is not None],
            "created_at": utc_now(),
        }
        target_min = float(self.settings.render["target_min"])
        target_max = float(self.settings.render["target_max"])
        duration = float(info.get("duration") or 0)
        if duration < target_min:
            qa["warnings"].append(f"Final duration {duration:.1f}s is under the {target_min:.0f}s target.")
        if duration > target_max + 0.75:
            qa["warnings"].append(f"Final duration {duration:.1f}s is over the {target_max:.0f}s target. Trim or shorten the script.")
        self.project["qa"] = qa
        self.project["final"] = {
            "file": self._rel(final),
            "thumbnail": self._rel(thumb),
            "duration": info.get("duration"),
            "width": info.get("width"),
            "height": info.get("height"),
            "fps": info.get("fps"),
        }
        self.usage.add_run(self.project["usage"])
        self._save()
        self.log(f"Exported {final} ({duration:.1f}s).", "success")
        self._set_step("export", "done", f"{duration:.1f}s · {info.get('width')}×{info.get('height')}", 100)


class JobManager:
    def __init__(self, settings: Settings, projects: ProjectManager, registry: ModelRegistry, usage: UsageTracker) -> None:
        self.settings = settings
        self.projects = projects
        self.registry = registry
        self.usage = usage
        self._lock = threading.Lock()
        self._runners: dict[str, PipelineRunner] = {}

    def start(self, project_id: str) -> dict[str, Any]:
        with self._lock:
            runner = self._runners.get(project_id)
            if runner and runner.thread.is_alive():
                raise RuntimeError("This project is already running")
            project = self.projects.get(project_id)
            # A completed project can be re-run after edits (voices, script, models,
            # hardware). Reset transient state for a fresh run, preserving edits.
            project["status"] = "running"
            project["error"] = None
            project["review"] = None
            project["logs"] = []
            project["usage"] = new_usage()
            project["qa"] = {}
            project["final"] = {}
            project["stitched"] = None
            for step in project.get("steps", []):
                step.update({"status": "pending", "detail": "", "progress": 0})
            for seg in project.get("segments", []):
                seg.update({"status": "pending", "file": None, "base": None, "last_frame": None, "error": None, "warnings": []})
            self.projects.save(project)
            runner = PipelineRunner(project, manager=self.projects, registry=self.registry, usage=self.usage, settings=self.settings)
            self._runners[project_id] = runner
            runner.start()
            return {"started": True, "project_id": project_id}

    def runner(self, project_id: str) -> PipelineRunner | None:
        with self._lock:
            return self._runners.get(project_id)

    def cancel(self, project_id: str) -> bool:
        runner = self.runner(project_id)
        if not runner:
            return False
        runner.cancel_event.set()
        with runner.gate:
            runner.gate.notify_all()
        return True

    def active(self) -> list[str]:
        with self._lock:
            return [pid for pid, r in self._runners.items() if r.thread.is_alive()]

    def cleanup(self) -> None:
        with self._lock:
            dead = [pid for pid, r in self._runners.items() if not r.thread.is_alive()]
            for pid in dead:
                self._runners.pop(pid, None)
