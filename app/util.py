from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IS_WINDOWS = os.name == "nt"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def slugify(text: str, fallback: str = "project") -> str:
    text = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return (text or fallback)[:42]


def estimate_tokens(text: str) -> int:
    """Cheap token estimate that works without a tokenizer.

    Used only for the usage dashboard; video diffusion does not consume LLM tokens.
    """
    if not text:
        return 0
    return max(1, int(round(len(text) / 4.0)))


def read_json(path: Path, default: Any = None) -> Any:
    # Windows can briefly deny access while another thread atomically replaces
    # the file. Retry a few times instead of reporting a project as missing.
    last: Exception | None = None
    for attempt in range(8):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, PermissionError) as exc:
            last = exc
            time.sleep(0.02 + attempt * 0.01)
        except Exception:
            return default
    return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
        # os.replace is atomic, but on Windows an open reader can make it fail
        # with WinError 5. Retry briefly; readers are short-lived.
        last: Exception | None = None
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                return
            except PermissionError as exc:
                last = exc
                time.sleep(0.02 + attempt * 0.015)
        if last is not None:
            raise last
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def run_cmd(
    cmd: list[str],
    *,
    cwd: str | Path | None = None,
    timeout: float | None = None,
    env: dict[str, str] | None = None,
    input_bytes: bytes | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        input=input_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        env=env,
        creationflags=NO_WINDOW,
    )
    if check and proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace")[-2500:]
        out = proc.stdout.decode("utf-8", "replace")[-1000:]
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(cmd[:3])}...\n{err}\n{out}")
    return proc


def python_exe() -> str:
    return sys.executable


def short(text: str, n: int = 160) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


class Timer:
    def __init__(self) -> None:
        self.start = time.perf_counter()

    @property
    def elapsed(self) -> float:
        return round(time.perf_counter() - self.start, 2)
