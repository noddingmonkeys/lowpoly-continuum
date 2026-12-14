"""Download and install optional local models without leaving the UI."""
from __future__ import annotations

import copy
import os
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from typing import Any

from .config import Settings
from .registry import ModelRegistry


def _fmt_mb(value: float) -> str:
    return f"{value / (1024 * 1024):.0f} MB"


class DownloadManager:
    """Background installer for the free/local model pool.

    Only CPU-friendly models are installed automatically. ComfyUI video models
    are multi-GB and need a supported discrete GPU, so they stay manual.
    """

    def __init__(self, settings: Settings, registry: ModelRegistry) -> None:
        self.settings = settings
        self.registry = registry
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._threads: dict[str, threading.Thread] = {}

    # -- status ------------------------------------------------------------
    def status(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._jobs)

    def _update(self, model_id: str, **patch: Any) -> None:
        with self._lock:
            job = self._jobs.setdefault(model_id, {})
            job.update(patch)

    # -- control -----------------------------------------------------------
    def start(self, model_id: str) -> dict[str, Any]:
        with self._lock:
            thread = self._threads.get(model_id)
            if thread and thread.is_alive():
                return copy.deepcopy(self._jobs.get(model_id) or {"state": "working"})
        if model_id == "kokoro":
            target = self._install_kokoro
        elif model_id == "piper":
            target = self._install_piper
        elif model_id == "edge-tts":
            target = self._install_edge
        else:
            raise ValueError(f"No automatic download for model '{model_id}'.")
        self._update(model_id, state="working", percent=0, detail="Starting…", error=None)
        thread = threading.Thread(target=self._guard, args=(model_id, target), name=f"download-{model_id}", daemon=True)
        with self._lock:
            self._threads[model_id] = thread
        thread.start()
        return self.status().get(model_id, {})

    def _guard(self, model_id: str, fn: Any) -> None:
        try:
            fn(model_id)
            self.registry.invalidate()
            self._update(model_id, state="done", percent=100, detail="Installed. Refreshing the model pool.")
        except Exception as exc:  # noqa: BLE001 - surfaced in the UI
            self._update(model_id, state="error", detail=f"{type(exc).__name__}: {exc}", error=str(exc))

    # -- helpers -----------------------------------------------------------
    def _download(
        self,
        model_id: str,
        url: str,
        dest: Path,
        *,
        start: float,
        end: float,
        label: str,
        min_bytes: int = 1024,
    ) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and dest.stat().st_size >= min_bytes:
            return dest
        if dest.exists():
            dest.unlink(missing_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        tmp.unlink(missing_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "LowPolyContinuum/0.1"})
        with urllib.request.urlopen(req, timeout=120) as response:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            with open(tmp, "wb") as fh:
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if total:
                        pct = start + (end - start) * (done / total)
                        self._update(model_id, percent=round(pct, 1), detail=f"{label} · {_fmt_mb(done)} / {_fmt_mb(total)}")
                    else:
                        self._update(model_id, detail=f"{label} · {_fmt_mb(done)}")
        if total and done < total:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Incomplete download for {dest.name} ({done}/{total} bytes)")
        if done < min_bytes:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Downloaded file is too small: {dest.name}")
        os.replace(tmp, dest)
        return dest

    def _pip_install(self, model_id: str, packages: list[str], detail: str) -> None:
        self._update(model_id, percent=2, detail=detail)
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-q", *packages],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=1800,
            **kwargs,
        )
        if proc.returncode != 0:
            tail = proc.stdout.decode("utf-8", "replace")[-800:]
            raise RuntimeError(f"pip install failed: {tail}")

    # -- installers --------------------------------------------------------
    def _install_kokoro(self, model_id: str) -> None:
        self._pip_install(model_id, ["kokoro-onnx", "soundfile"], "Installing Kokoro runtime (CPU)…")
        base = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
        target = self.settings.models_dir / "kokoro"
        onnx = target / "kokoro-v1.0.onnx"
        voices = target / "voices-v1.0.bin"
        if not onnx.is_file() or onnx.stat().st_size < 300_000_000:
            self._download(
                model_id,
                f"{base}/kokoro-v1.0.onnx",
                onnx,
                start=3,
                end=92,
                label="Kokoro model",
                min_bytes=300_000_000,
            )
        if not voices.is_file() or voices.stat().st_size < 20_000_000:
            self._download(
                model_id,
                f"{base}/voices-v1.0.bin",
                voices,
                start=92,
                end=99,
                label="Kokoro voices",
                min_bytes=20_000_000,
            )
        self.settings.models["kokoro_onnx"] = str(onnx.relative_to(self.settings.root)).replace("\\", "/")
        self.settings.models["kokoro_voices"] = str(voices.relative_to(self.settings.root)).replace("\\", "/")
        self.settings.save()

    def _install_edge(self, model_id: str) -> None:
        self._pip_install(model_id, ["edge-tts"], "Installing Edge neural voices…")

    def _install_piper(self, model_id: str) -> None:
        self._pip_install(model_id, ["piper-tts"], "Installing Piper runtime (CPU)…")
        base = self.settings.models_dir / "piper"
        voice_dir = base / "voices"
        voice_dir.mkdir(parents=True, exist_ok=True)
        stem = "en_GB-alba-medium"
        onnx = voice_dir / f"{stem}.onnx"
        if not onnx.is_file() or onnx.stat().st_size < 50_000_000:
            hf = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alba/medium/{stem}.onnx"
            self._download(
                model_id,
                hf,
                onnx,
                start=8,
                end=96,
                label="Piper voice · Alba (British)",
                min_bytes=50_000_000,
            )
        json_path = voice_dir / f"{stem}.onnx.json"
        if not json_path.is_file() or json_path.stat().st_size < 1000:
            hf = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alba/medium/{stem}.onnx.json"
            self._download(model_id, hf, json_path, start=96, end=99, label="Piper voice config")
        self.settings.models["piper_model"] = str(onnx.relative_to(self.settings.root)).replace("\\", "/")
        self.settings.save()
