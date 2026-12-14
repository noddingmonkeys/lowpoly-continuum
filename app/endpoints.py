"""Remote ComfyUI GPU pool.

Free GPU notebooks (Colab, Kaggle, a friend's machine) each expose a temporary
HTTPS tunnel. This module keeps an ordered pool of those endpoints, tracks a
per-endpoint weekly time budget, and picks the next one when a tunnel dies.

The app has always supported one ``comfyui_url``; an empty endpoint list is
migrated to a single local endpoint so older configs keep working.
"""
from __future__ import annotations

import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config import Settings

AUTO = "auto"
DEFAULT_ID = "local"
MAX_ENDPOINTS = 12
USER_AGENT = "LowPolyContinuum/0.1"


def _positive_float(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, min(10000.0, float(value)))
    except (TypeError, ValueError):
        return default


def normalize_url(value: Any) -> str:
    url = str(value or "").strip().rstrip("/")
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.I):
        url = "http://" + url
    return url


def _slug(value: Any) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (text or "gpu")[:36]


def _default_endpoint(settings: Settings) -> dict[str, Any]:
    url = normalize_url(settings.models.get("comfyui_url") or "http://127.0.0.1:8188")
    local = url.startswith(("http://127.", "http://localhost", "http://0.0.0.0"))
    return {
        "id": DEFAULT_ID,
        "label": "Local ComfyUI" if local else "ComfyUI",
        "url": url,
        "workflow": "",
        "enabled": True,
        "weekly_hours": 0.0,
    }


def normalized(settings: Settings) -> list[dict[str, Any]]:
    """Return a clean, stable endpoint list without writing the config."""
    raw = settings.models.get("comfyui_endpoints")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(raw, list):
        for index, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            url = normalize_url(item.get("url"))
            if not url:
                continue
            base = _slug(item.get("id") or item.get("label") or f"gpu-{index + 1}")
            endpoint_id = base
            suffix = 2
            while endpoint_id in seen:
                endpoint_id = f"{base}-{suffix}"
                suffix += 1
            seen.add(endpoint_id)
            rows.append(
                {
                    "id": endpoint_id,
                    "label": str(item.get("label") or f"GPU {index + 1}").strip()[:60],
                    "url": url,
                    "workflow": str(item.get("workflow") or "").strip(),
                    "enabled": item.get("enabled", True) is not False,
                    "weekly_hours": _positive_float(item.get("weekly_hours")),
                }
            )
    if not rows:
        rows = [_default_endpoint(settings)]
    return rows[:MAX_ENDPOINTS]


def active_id(settings: Settings) -> str:
    rows = normalized(settings)
    value = str(settings.models.get("comfyui_active") or AUTO).strip()
    if value in {AUTO, ""}:
        return AUTO
    return value if any(row["id"] == value for row in rows) else AUTO


def save(settings: Settings, rows: list[dict[str, Any]], active: str | None = None) -> None:
    cleaned = normalized(
        Settings(
            raw={
                **settings.raw,
                "models": {**settings.models, "comfyui_endpoints": rows},
            },
            root=settings.root,
        )
    )
    chosen = active if active is not None else active_id(settings)
    if chosen != AUTO and not any(row["id"] == chosen for row in cleaned):
        chosen = AUTO
    settings.models["comfyui_endpoints"] = cleaned
    settings.models["comfyui_active"] = chosen
    # Keep the legacy key useful for tools that still read it.
    preferred = next((row for row in cleaned if row["id"] == chosen), cleaned[0] if cleaned else None)
    if preferred:
        settings.models["comfyui_url"] = preferred["url"]
    settings.save()


def upsert(settings: Settings, data: dict[str, Any]) -> dict[str, Any]:
    url = normalize_url(data.get("url"))
    if not url:
        raise ValueError("A tunnel URL is required.")
    rows = normalized(settings)
    endpoint_id = _slug(data.get("id")) if data.get("id") else _slug(data.get("label") or "gpu")
    if endpoint_id == AUTO:
        endpoint_id = "auto-gpu"
    existing_ids = {row["id"] for row in rows}
    if endpoint_id not in existing_ids and len(rows) >= MAX_ENDPOINTS:
        raise ValueError(f"At most {MAX_ENDPOINTS} GPU endpoints are supported.")
    label = str(data.get("label") or "").strip()[:60] or f"GPU {len(rows) + 1}"
    workflow = str(data.get("workflow") or "").strip()
    weekly_hours = _positive_float(data.get("weekly_hours"))
    enabled = data.get("enabled", True) is not False
    row = {
        "id": endpoint_id,
        "label": label,
        "url": url,
        "workflow": workflow,
        "enabled": enabled,
        "weekly_hours": weekly_hours,
    }
    found = False
    for index, current in enumerate(rows):
        if current["id"] == endpoint_id:
            rows[index] = row
            found = True
            break
    if not found:
        rows.append(row)
    save(settings, rows)
    return row


def remove(settings: Settings, endpoint_id: str) -> None:
    rows = normalized(settings)
    remaining = [row for row in rows if row["id"] != endpoint_id]
    if len(remaining) == len(rows):
        raise KeyError(endpoint_id)
    save(settings, remaining)


def set_active(settings: Settings, endpoint_id: str) -> None:
    endpoint_id = str(endpoint_id or "").strip()
    if endpoint_id != AUTO and not any(row["id"] == endpoint_id for row in normalized(settings)):
        raise ValueError(f"Unknown GPU endpoint: {endpoint_id}")
    rows = normalized(settings)
    save(settings, rows, active=endpoint_id)


def workflow_path(settings: Settings, endpoint: dict[str, Any]):
    raw = str(endpoint.get("workflow") or settings.models.get("comfyui_workflow") or "").strip()
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else settings.root / path


def reachable(url: str, timeout: float = 1.2) -> bool:
    try:
        req = urllib.request.Request(
            normalize_url(url) + "/system_stats",
            headers={"User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= getattr(resp, "status", 200) < 500
    except Exception:
        return False


def online_map(urls: list[str], timeout: float = 1.2) -> dict[str, bool]:
    unique = sorted({normalize_url(url) for url in urls if normalize_url(url)})
    if not unique:
        return {}
    workers = min(8, len(unique))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda url: reachable(url, timeout), unique))
    return dict(zip(unique, results))


def _summary(usage: Any, endpoint_id: str) -> dict[str, Any]:
    if usage is None or not hasattr(usage, "endpoint_summary"):
        return {}
    try:
        return usage.endpoint_summary(endpoint_id)
    except Exception:
        return {}


def candidates(settings: Settings, usage: Any = None) -> list[dict[str, Any]]:
    """Online-or-not, this is the order the renderer should try endpoints.

    The active endpoint goes first. In auto mode, endpoints with the most
    remaining weekly budget are tried first so several free GPUs share the load.
    Exhausted budgets are skipped; an empty list lets the caller explain why.
    """
    rows = [row for row in normalized(settings) if row["enabled"]]
    usable: list[dict[str, Any]] = []
    for row in rows:
        limit = float(row["weekly_hours"])
        used = float(_summary(usage, row["id"]).get("week_hours") or 0)
        if limit > 0 and used >= limit - 1e-6:
            continue
        usable.append(row)
    if not usable:
        return []
    active = active_id(settings)
    if active != AUTO:
        usable.sort(key=lambda row: row["id"] != active)
    else:
        def rank(row: dict[str, Any]) -> tuple[int, float]:
            limit = float(row["weekly_hours"])
            if limit <= 0:
                return (1, 0.0)
            used = float(_summary(usage, row["id"]).get("week_hours") or 0)
            return (0, -(limit - used))

        usable.sort(key=rank)
    return usable


def public_state(settings: Settings, usage: Any = None, force: bool = True) -> dict[str, Any]:
    rows = normalized(settings)
    checks = online_map([row["url"] for row in rows], timeout=1.0 if not force else 1.4)
    active = active_id(settings)
    preferred = None
    if active == AUTO:
        for row in rows:
            if row["enabled"] and checks.get(row["url"]):
                preferred = row["id"]
                break
    endpoints: list[dict[str, Any]] = []
    for row in rows:
        summary = _summary(usage, row["id"])
        used = float(summary.get("week_hours") or 0)
        limit = float(row["weekly_hours"])
        online = bool(checks.get(row["url"]))
        wf = workflow_path(settings, row)
        workflow_ok = bool(wf and wf.is_file())
        exhausted = bool(limit > 0 and used >= limit - 1e-6)
        if not row["enabled"]:
            detail = "Disabled."
        elif not online:
            detail = "Tunnel offline. Start the notebook, then refresh."
        elif not workflow_ok:
            detail = f"Workflow template not found: {wf or '(not set)'}"
        elif exhausted:
            detail = "Weekly budget reached. Switch GPUs or raise the limit."
        else:
            detail = "Ready."
        endpoints.append(
            {
                **row,
                "online": online,
                "workflow_ok": workflow_ok,
                "workflow_path": str(wf) if wf else "",
                "active": row["id"] == active,
                "preferred": row["id"] == preferred,
                "budget_exhausted": exhausted,
                "used_hours": round(used, 3),
                "remaining_hours": round(max(0.0, limit - used), 3) if limit > 0 else None,
                "detail": detail,
                "usage": summary,
            }
        )
    return {
        "active": active,
        "preferred": preferred,
        "week_start": getattr(usage, "week_start", lambda: None)() if usage is not None else None,
        "endpoints": endpoints,
        "online": sum(1 for row in endpoints if row["online"]),
    }
