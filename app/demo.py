"""Procedural low-poly PS3-style renderer.

This is deliberately dependency-light (Pillow + ffmpeg). It is the zero-download
"demo" video model: it makes the complete workflow testable on any machine and
also produces the default low-poly keyframe used to anchor real I2V models.

It is not an AI generator. The UI labels it clearly as a placeholder.
"""
from __future__ import annotations

import hashlib
import math
import random
import wave
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import media
from .util import run_cmd


def _clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))  # type: ignore[return-value]


def _shade(c: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(v * amount))) for v in c)  # type: ignore[return-value]


def _palette(name: str, seed: int) -> dict[str, tuple[int, int, int]]:
    name_hash = int(hashlib.sha1(name.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random((name_hash ^ seed) & 0xFFFFFFFF)
    base_hue = rng.random()
    # Fixed, moody PS3-ish palette with per-character variation.
    skins = [
        (196, 152, 118),
        (168, 120, 92),
        (214, 174, 136),
        (138, 98, 76),
        (224, 186, 150),
    ]
    hair = [
        (38, 34, 42),
        (76, 51, 40),
        (118, 84, 50),
        (196, 196, 204),
        (52, 58, 84),
    ]
    jackets = [
        (56, 78, 102),
        (94, 58, 62),
        (62, 92, 76),
        (104, 88, 56),
        (74, 58, 96),
    ]
    accents = [
        (224, 108, 117),
        (97, 175, 239),
        (152, 195, 121),
        (229, 192, 123),
        (198, 120, 221),
    ]
    idx = int(base_hue * 1000) % len(skins)
    return {
        "skin": skins[idx],
        "skin_dark": _shade(skins[idx], 0.72),
        "skin_light": _shade(skins[idx], 1.12),
        "hair": hair[(idx + 1) % len(hair)],
        "hair_light": _shade(hair[(idx + 1) % len(hair)], 1.35),
        "jacket": jackets[(idx + 2) % len(jackets)],
        "jacket_dark": _shade(jackets[(idx + 2) % len(jackets)], 0.65),
        "accent": accents[(idx + 3) % len(accents)],
        "outline": (18, 18, 24),
    }


class DemoScene:
    def __init__(self, width: int, height: int, character: str, seed: int, detail: float = 1.0) -> None:
        self.width = width
        self.height = height
        self.character = character
        self.seed = seed
        self.detail = detail
        self.margin = max(24, int(width * 0.14))
        self.bg_w = width + self.margin * 2
        self.bg_h = height + self.margin * 2
        self.palette = _palette(character, seed)
        self.bg = self._background()
        self.vignette = self._vignette()
        self.grain = Image.effect_noise((width, height), 16).convert("L")

    def _background(self) -> Image.Image:
        rng = random.Random(self.seed ^ 0x5EED)
        W, H = self.bg_w, self.bg_h
        img = Image.new("RGB", (W, H), (18, 24, 38))
        draw = ImageDraw.Draw(img)
        top = (24, 32, 54)
        mid = (92, 78, 96)
        low = (208, 128, 92)
        for y in range(H):
            t = y / max(1, H - 1)
            if t < 0.62:
                c = _mix(top, mid, t / 0.62)
            else:
                c = _mix(mid, low, (t - 0.62) / 0.38)
            draw.line([(0, y), (W, y)], fill=c)
        # Sun / gas giant.
        sun_x = W * (0.68 + rng.uniform(-0.05, 0.05))
        sun_y = H * 0.30
        sun_r = H * 0.10
        for i in range(5, 0, -1):
            rr = sun_r * (1 + i * 0.13)
            draw.ellipse([sun_x - rr, sun_y - rr, sun_x + rr, sun_y + rr], fill=_mix((236, 174, 122), low, i / 7))
        draw.ellipse([sun_x - sun_r, sun_y - sun_r, sun_x + sun_r, sun_y + sun_r], fill=(255, 214, 164))
        draw.ellipse(
            [sun_x - sun_r * 0.7, sun_y - sun_r * 0.82, sun_x + sun_r * 0.75, sun_y + sun_r * 0.55],
            fill=(255, 232, 196),
        )
        # Mountain layers, flat shaded.
        horizon = H * 0.57
        layers = [
            (0.00, (46, 48, 68), 0.16),
            (0.10, (38, 42, 58), 0.22),
            (0.20, (30, 34, 48), 0.28),
        ]
        for depth, color, amp in layers:
            pts: list[tuple[float, float]] = [(0, horizon + depth * H)]
            x = 0.0
            while x < W:
                step = rng.uniform(0.06, 0.16) * W
                peak = horizon + depth * H - rng.uniform(0.02, amp) * H
                pts.append((x, peak))
                x += step
            pts += [(W, horizon + depth * H), (W, H), (0, H)]
            draw.polygon(pts, fill=color)
            # A few highlighted facets.
            for _ in range(6):
                fx = rng.uniform(0, W)
                fy = horizon + depth * H - rng.uniform(0.01, 0.08) * H
                w = rng.uniform(0.03, 0.10) * W
                draw.polygon(
                    [(fx, fy), (fx + w, fy - w * 0.2), (fx + w * 0.8, fy + w * 0.35)],
                    fill=_shade(color, 1.28),
                )
        # Ground plane + perspective grid (drawn over a copy so the sky stays intact).
        ground = img.copy()
        gd = ImageDraw.Draw(ground)
        gd.rectangle([0, horizon, W, H], fill=(26, 28, 36))
        for i in range(14):
            y = horizon + (H - horizon) * (i / 14.0) ** 2.1
            gd.line([(0, y), (W, y)], fill=_mix((34, 36, 46), (18, 20, 28), i / 14.0), width=2)
        for i in range(-10, 11):
            x = W / 2 + i * W * 0.12
            gd.line([(x, horizon), (W / 2 + i * W * 0.42, H)], fill=(36, 38, 48), width=2)
        img.paste(ground, (0, 0))
        # Floating low-poly shards.
        for _ in range(18):
            sx = rng.uniform(0, W)
            sy = rng.uniform(horizon * 0.25, horizon * 1.1)
            size = rng.uniform(4, 16) * self.detail
            color = _mix((84, 82, 104), (160, 132, 120), rng.random())
            angle = rng.uniform(0, math.tau)
            pts = []
            for k in range(3):
                a = angle + k * math.tau / 3
                pts.append((sx + math.cos(a) * size, sy + math.sin(a) * size))
            draw.polygon(pts, fill=color)
        return img.filter(ImageFilter.GaussianBlur(0.4))

    def _vignette(self) -> Image.Image:
        w, h = self.width, self.height
        mask = Image.new("L", (w, h), 0)
        md = ImageDraw.Draw(mask)
        md.ellipse([w * 0.02, h * 0.02, w * 0.98, h * 0.98], fill=255)
        return mask.filter(ImageFilter.GaussianBlur(max(18, int(min(w, h) * 0.07))))

    def frame(self, t: float, amp: float = 0.0, mouth: bool = False) -> Image.Image:
        w, h = self.width, self.height
        ox = int(math.sin(t * 0.13) * self.margin * 0.30 + t * 1.7)
        oy = int(math.cos(t * 0.09) * self.margin * 0.18)
        ox = max(-self.margin, min(self.margin, ox))
        oy = max(-self.margin, min(self.margin, oy))
        frame = self.bg.crop((self.margin + ox, self.margin + oy, self.margin + ox + w, self.margin + oy + h))
        draw = ImageDraw.Draw(frame, "RGBA")
        self._character(draw, t, amp if mouth else 0.0, w, h)
        # Atmospheric foreground motes.
        rng = random.Random(self.seed + int(t * 4))
        for _ in range(20):
            x = rng.uniform(0, w)
            y = rng.uniform(0, h)
            r = rng.uniform(0.5, 1.8)
            draw.ellipse([x, y, x + r, y + r], fill=(210, 190, 150, 50))
        # Vignette (mask is bright in the centre) and grain.
        frame = Image.composite(frame, Image.new("RGB", (w, h), (4, 5, 10)), self.vignette)
        noise = Image.merge("RGB", (self.grain, self.grain, self.grain))
        frame = ImageChops.add(frame, noise, scale=1.0, offset=-128)
        # Subtle scanline / PS3-era texture.
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for y in range(0, h, 3):
            od.line([(0, y), (w, y)], fill=(0, 0, 0, 14))
        frame = Image.alpha_composite(frame.convert("RGBA"), overlay).convert("RGB")
        return frame

    def _character(self, draw: ImageDraw.ImageDraw, t: float, amp: float, w: int, h: int) -> None:
        p = self.palette
        bob = math.sin(t * 1.6) * h * 0.006
        sway = math.sin(t * 0.9) * w * 0.003
        cx = w * 0.50 + sway
        cy = h * 0.63 + bob
        r = h * 0.205
        # Shoulders / jacket.
        shoulder_y = cy + r * 0.95
        draw.polygon(
            [
                (cx - r * 1.6, h + 10),
                (cx - r * 1.10, shoulder_y + r * 0.10),
                (cx - r * 0.34, shoulder_y - r * 0.18),
                (cx + r * 0.34, shoulder_y - r * 0.18),
                (cx + r * 1.10, shoulder_y + r * 0.10),
                (cx + r * 1.6, h + 10),
            ],
            fill=p["jacket"],
            outline=p["outline"],
            width=max(2, int(h * 0.004)),
        )
        draw.polygon(
            [
                (cx - r * 0.34, shoulder_y - r * 0.18),
                (cx, shoulder_y + r * 0.55),
                (cx + r * 0.34, shoulder_y - r * 0.18),
                (cx + r * 0.18, shoulder_y + r * 0.78),
                (cx - r * 0.18, shoulder_y + r * 0.78),
            ],
            fill=p["jacket_dark"],
        )
        # Neck.
        draw.polygon(
            [
                (cx - r * 0.30, cy + r * 0.55),
                (cx + r * 0.30, cy + r * 0.55),
                (cx + r * 0.38, shoulder_y + r * 0.12),
                (cx - r * 0.38, shoulder_y + r * 0.12),
            ],
            fill=p["skin_dark"],
            outline=p["outline"],
            width=max(2, int(h * 0.003)),
        )
        # Head: faceted polygon.
        face = [
            (cx - r * 0.58, cy - r * 0.64),
            (cx - r * 0.22, cy - r * 0.95),
            (cx + r * 0.24, cy - r * 0.94),
            (cx + r * 0.60, cy - r * 0.58),
            (cx + r * 0.66, cy + r * 0.02),
            (cx + r * 0.46, cy + r * 0.52),
            (cx + r * 0.02, cy + r * 0.82),
            (cx - r * 0.44, cy + r * 0.52),
            (cx - r * 0.64, cy + r * 0.02),
        ]
        draw.polygon(face, fill=p["skin"], outline=p["outline"], width=max(2, int(h * 0.004)))
        # Left/right facets.
        draw.polygon([face[0], face[1], (cx, cy - r * 0.20), (cx - r * 0.48, cy + r * 0.18)], fill=p["skin_dark"])
        draw.polygon([face[3], face[4], (cx + r * 0.44, cy + r * 0.22), (cx, cy - r * 0.20)], fill=p["skin_light"])
        draw.polygon([face[6], face[7], (cx - r * 0.20, cy + r * 0.38)], fill=p["skin_dark"])
        # Hair.
        hair = [
            (cx - r * 0.70, cy - r * 0.30),
            (cx - r * 0.54, cy - r * 0.88),
            (cx - r * 0.10, cy - r * 1.10),
            (cx + r * 0.42, cy - r * 0.96),
            (cx + r * 0.70, cy - r * 0.52),
            (cx + r * 0.50, cy - r * 0.64),
            (cx + r * 0.12, cy - r * 0.76),
            (cx - r * 0.30, cy - r * 0.62),
        ]
        draw.polygon(hair, fill=p["hair"], outline=p["outline"], width=max(2, int(h * 0.003)))
        draw.polygon(
            [(cx - r * 0.54, cy - r * 0.88), (cx - r * 0.10, cy - r * 1.10), (cx + r * 0.18, cy - r * 0.86), (cx - r * 0.20, cy - r * 0.70)],
            fill=p["hair_light"],
        )
        # Side hair chunk.
        draw.polygon(
            [(cx - r * 0.66, cy - r * 0.50), (cx - r * 0.48, cy + r * 0.10), (cx - r * 0.66, cy + r * 0.55), (cx - r * 0.80, cy - r * 0.05)],
            fill=p["hair"],
            outline=p["outline"],
            width=max(1, int(h * 0.002)),
        )
        # Eyes.
        blink_phase = (t + (self.seed % 37) * 0.17) % 4.7
        blink = 1.0 if blink_phase < 0.11 else 0.0
        eye_y = cy - r * 0.10
        eye_dx = r * 0.28
        eye_w = r * 0.16
        eye_h = r * (0.12 * (1.0 - blink) + 0.012)
        for sign in (-1, 1):
            ex = cx + sign * eye_dx
            draw.polygon(
                [(ex - eye_w, eye_y), (ex, eye_y - eye_h), (ex + eye_w, eye_y), (ex, eye_y + eye_h * 0.55)],
                fill=(238, 236, 230),
                outline=p["outline"],
                width=max(1, int(h * 0.002)),
            )
            if blink < 0.5:
                draw.ellipse([ex - eye_w * 0.32, eye_y - eye_h * 0.38, ex + eye_w * 0.32, eye_y + eye_h * 0.38], fill=(42, 38, 42))
        # Brows.
        for sign in (-1, 1):
            ex = cx + sign * eye_dx
            draw.line(
                [(ex - eye_w * 1.1, eye_y - r * 0.20), (ex + eye_w * 1.0, eye_y - r * 0.23)],
                fill=p["outline"],
                width=max(2, int(h * 0.007)),
            )
        # Nose.
        draw.polygon(
            [(cx - r * 0.04, cy + r * 0.02), (cx + r * 0.10, cy + r * 0.28), (cx - r * 0.10, cy + r * 0.28)],
            fill=p["skin_dark"],
            outline=p["outline"],
            width=max(1, int(h * 0.002)),
        )
        # Mouth, driven by audio amplitude.
        mouth_y = cy + r * 0.50
        mouth_w = r * (0.30 + 0.06 * amp)
        open_h = r * (0.03 + 0.18 * _clamp(amp))
        draw.polygon(
            [
                (cx - mouth_w, mouth_y),
                (cx, mouth_y - open_h * 0.22),
                (cx + mouth_w, mouth_y),
                (cx, mouth_y + open_h),
            ],
            fill=(58, 24, 30),
            outline=p["outline"],
            width=max(1, int(h * 0.002)),
        )
        if amp > 0.18:
            draw.line(
                [(cx - mouth_w * 0.62, mouth_y + open_h * 0.10), (cx + mouth_w * 0.62, mouth_y + open_h * 0.10)],
                fill=(224, 214, 198),
                width=max(1, int(h * 0.004)),
            )
        # Rim light on the left edge.
        draw.polygon(
            [
                (cx - r * 0.64, cy + r * 0.02),
                (cx - r * 0.44, cy + r * 0.52),
                (cx - r * 0.30, cy + r * 0.42),
                (cx - r * 0.50, cy - r * 0.10),
            ],
            fill=(*p["accent"], 70),
        )
        # Ear.
        draw.polygon(
            [(cx - r * 0.64, cy - r * 0.02), (cx - r * 0.82, cy + r * 0.12), (cx - r * 0.64, cy + r * 0.30)],
            fill=p["skin_dark"],
            outline=p["outline"],
            width=max(1, int(h * 0.002)),
        )


_SCENE_CACHE: dict[tuple[int, int, int, str], DemoScene] = {}


def get_scene(width: int, height: int, character: str, seed: int, detail: float = 1.0) -> DemoScene:
    key = (width, height, seed, character, round(float(detail), 2))
    scene = _SCENE_CACHE.get(key)
    if scene is None:
        scene = DemoScene(width, height, character, seed, detail=detail)
        if len(_SCENE_CACHE) > 4:
            _SCENE_CACHE.clear()
        _SCENE_CACHE[key] = scene
    return scene


def _scale_frame(frame: Image.Image, width: int, height: int) -> Image.Image:
    if frame.size == (width, height):
        return frame
    return frame.resize((width, height), Image.Resampling.LANCZOS)


def render_keyframe(
    out_png: str | Path,
    *,
    width: int,
    height: int,
    character: str = "MARA",
    seed: int = 42,
    detail: float = 1.0,
) -> Path:
    scene = get_scene(width, height, character, seed, detail)
    frame = scene.frame(0.0, 0.0, mouth=False)
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)
    frame.save(out, quality=95)
    return out


def audio_envelope(audio_path: str | Path | None, duration: float, fps: int) -> list[float]:
    n = max(1, int(round(duration * fps)))
    if not audio_path or not Path(audio_path).exists():
        return [0.0] * n
    try:
        with wave.open(str(audio_path), "rb") as wf:
            nch = wf.getnchannels()
            sw = wf.getsampwidth()
            rate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
    except Exception:
        return [0.0] * n
    if sw != 2:
        return [0.0] * n
    import struct

    total_frames = len(raw) // (2 * nch)
    values: list[float] = []
    step = max(1, rate // fps)
    for i in range(n):
        start = min(total_frames, i * step)
        end = min(total_frames, start + step)
        if end <= start:
            values.append(0.0)
            continue
        acc = 0.0
        count = 0
        for j in range(start, end, max(1, step // 12)):
            off = j * 2 * nch
            if off + 1 >= len(raw):
                break
            v = struct.unpack_from("<h", raw, off)[0] / 32768.0
            acc += v * v
            count += 1
        rms = math.sqrt(acc / max(1, count))
        values.append(_clamp(rms * 4.2))
    # Attack/release smoothing so the mouth does not chatter.
    smoothed: list[float] = []
    cur = 0.0
    for v in values:
        cur = v if v > cur else cur * 0.78 + v * 0.22
        smoothed.append(cur)
    peak = max(smoothed) or 1.0
    return [min(1.0, v / peak) for v in smoothed]


def render_segment(
    out_path: str | Path,
    *,
    reference: str | Path | None,
    audio: str | Path | None,
    start_time: float,
    duration: float,
    width: int,
    height: int,
    fps: int,
    character: str,
    seed: int,
    mouth: bool = False,
    detail: float = 1.0,
    scene_seed: int | None = None,
) -> dict[str, Any]:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    frames = max(1, int(round(duration * fps)))
    # The scene identity (palette, background, face) must stay stable across
    # segments or the "continuation" would visibly change character/scene.
    identity_seed = int(scene_seed) if scene_seed is not None else int(seed)
    scene = get_scene(width, height, character, identity_seed, detail)
    envelope = audio_envelope(audio, duration, fps) if mouth else [0.0] * frames
    ffmpeg = media.ffmpeg_path()
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-s",
        f"{width}x{height}",
        "-pix_fmt",
        "rgb24",
        "-r",
        str(fps),
        "-i",
        "-",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "19" if detail >= 1.1 else "21",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out),
    ]
    proc = __import__("subprocess").Popen(cmd, stdin=__import__("subprocess").PIPE, stdout=__import__("subprocess").PIPE, stderr=__import__("subprocess").PIPE, creationflags=getattr(__import__("subprocess"), "CREATE_NO_WINDOW", 0) if __import__("os").name == "nt" else 0)
    assert proc.stdin is not None
    pipe_error: Exception | None = None
    try:
        for i in range(frames):
            t = start_time + i / float(fps)
            if i == 0 and reference and Path(reference).exists():
                try:
                    with Image.open(reference) as ref:
                        frame = _scale_frame(ref.convert("RGB"), width, height)
                except Exception:
                    frame = scene.frame(t, envelope[i] if i < len(envelope) else 0.0, mouth=mouth)
            else:
                amp = envelope[i] if i < len(envelope) else 0.0
                frame = scene.frame(t, amp, mouth=mouth)
            try:
                proc.stdin.write(frame.tobytes())
            except (BrokenPipeError, OSError) as exc:
                pipe_error = exc
                break
    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
    stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    if proc.stdout:
        proc.stdout.close()
    if proc.stderr:
        proc.stderr.close()
    rc = proc.wait()
    if rc != 0 or not out.exists():
        raise RuntimeError(f"Demo renderer failed ({rc}): {stderr[-1500:]}")
    if pipe_error is not None and not out.exists():
        raise RuntimeError(f"Demo renderer pipe closed early: {pipe_error}")
    return {"frames": frames, "fps": fps, "seconds": duration, "renderer": "procedural"}
