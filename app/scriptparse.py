from __future__ import annotations

import hashlib
import re
from typing import Any

MAX_WORDS_PER_LINE = 30
MAX_CHARS_PER_LINE = 240

COLORS = [
    "#e06c75",
    "#61afef",
    "#98c379",
    "#e5c07b",
    "#c678dd",
    "#56b6c2",
    "#ff9f6e",
    "#7ee787",
]


def _color_for(name: str) -> str:
    digest = hashlib.sha1(name.encode("utf-8")).hexdigest()
    return COLORS[int(digest[:8], 16) % len(COLORS)]


def _parse_character_directive(value: str) -> tuple[str, dict[str, Any]]:
    name, _, tail = value.partition(":")
    name = name.strip()
    meta: dict[str, Any] = {
        "name": name,
        "voice": "",
        "rate": 0,
        "pitch": 0,
        "color": _color_for(name),
    }
    for part in tail.split(";"):
        if "=" not in part:
            continue
        key, _, val = part.partition("=")
        key = key.strip().lower()
        val = val.strip()
        if key in {"rate", "pitch"}:
            try:
                meta[key] = int(float(val))
            except ValueError:
                pass
        elif key in {"voice", "color"} and val:
            meta[key] = val
    return name, meta


def _split_sentences(text: str) -> list[str]:
    # Keep punctuation with each sentence.
    parts = re.split(r"(?<=[.!?…])\s+", text.strip())
    return [p.strip() for p in parts if p.strip()]


def split_dialogue(text: str, max_words: int = MAX_WORDS_PER_LINE, max_chars: int = MAX_CHARS_PER_LINE) -> list[str]:
    chunks: list[str] = []
    for sentence in _split_sentences(text):
        words = sentence.split()
        if len(words) <= max_words and len(sentence) <= max_chars:
            chunks.append(sentence)
            continue
        current: list[str] = []
        for word in words:
            candidate = " ".join(current + [word])
            if current and (len(current) >= max_words or len(candidate) > max_chars):
                chunks.append(" ".join(current))
                current = [word]
            else:
                current.append(word)
        if current:
            chunks.append(" ".join(current))
    # Merge adjacent sentences/fragments while they still fit one segment. This
    # keeps a script line as a single performance when possible, which sounds
    # better and avoids a tail-silence tax on every sentence.
    merged: list[str] = []
    for chunk in chunks:
        if (
            merged
            and len(merged[-1].split()) + len(chunk.split()) <= max_words
            and len(merged[-1]) + 1 + len(chunk) <= max_chars
        ):
            merged[-1] = merged[-1] + " " + chunk
        else:
            merged.append(chunk)
    return merged or ([text.strip()] if text.strip() else [])


def estimate_speech_seconds(text: str) -> float:
    words = max(1, len(text.split()))
    # ~150 wpm plus a small pause.
    return round(words / 2.5 + 0.45, 2)


def parse_script(text: str, default_voice: str = "") -> dict[str, Any]:
    title = "Untitled Scene"
    style = ""
    characters: dict[str, dict[str, Any]] = {}
    units: list[dict[str, Any]] = []

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
            continue
        lowered = line.lower()
        if lowered.startswith("# character ") or lowered.startswith("#character "):
            value = line.split("character", 1)[1].strip()
            name, meta = _parse_character_directive(value)
            if name:
                if not meta["voice"]:
                    meta["voice"] = default_voice
                characters[name] = meta
            continue
        if lowered.startswith("# style:"):
            style = line.split(":", 1)[1].strip()
            continue
        if lowered.startswith("# title:"):
            title = line.split(":", 1)[1].strip() or title
            continue
        if line.startswith("#"):
            continue  # other directive/comment

        if ":" in line:
            name, _, dialogue = line.partition(":")
            name = name.strip()
            dialogue = dialogue.strip()
        else:
            name, dialogue = "NARRATOR", line.strip()
        if not dialogue:
            continue
        if name not in characters:
            characters[name] = {
                "name": name,
                "voice": default_voice,
                "rate": 0,
                "pitch": 0,
                "color": _color_for(name),
            }
        for chunk in split_dialogue(dialogue):
            units.append(
                {
                    "index": len(units),
                    "character": name,
                    "text": chunk,
                    "estimated_seconds": estimate_speech_seconds(chunk),
                }
            )

    if not characters:
        characters["NARRATOR"] = {
            "name": "NARRATOR",
            "voice": default_voice,
            "rate": 0,
            "pitch": 0,
            "color": _color_for("NARRATOR"),
        }
    return {
        "title": title,
        "style": style,
        "characters": list(characters.values()),
        "units": units,
        "word_count": sum(len(u["text"].split()) for u in units),
    }
