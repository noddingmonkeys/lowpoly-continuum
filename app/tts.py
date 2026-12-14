from __future__ import annotations

import base64
import hashlib
import importlib.util
import os
import shutil
import time
import wave
from pathlib import Path
from typing import Any

from . import media
from .util import run_cmd

_VOICE_CACHE: tuple[float, list[dict[str, str]]] | None = None


def _ps(script: str, env: dict[str, str] | None = None, timeout: float = 120) -> str:
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    proc = run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded],
        env=full_env,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace") or proc.stdout.decode("utf-8", "replace"))
    return proc.stdout.decode("utf-8", "replace")


def list_windows_voices(force: bool = False) -> list[dict[str, str]]:
    global _VOICE_CACHE
    if os.name != "nt":
        return []
    if not force and _VOICE_CACHE and time.time() - _VOICE_CACHE[0] < 60:
        return _VOICE_CACHE[1]
    script = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  $s.GetInstalledVoices() | ForEach-Object {
    $i = $_.VoiceInfo
    Write-Output ($i.Name + "|" + $i.Culture + "|" + $i.Gender)
  }
} finally { $s.Dispose() }
"""
    try:
        out = _ps(script, timeout=20)
    except Exception:
        out = ""
    voices: list[dict[str, str]] = []
    for line in out.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) >= 3 and parts[0]:
            voices.append({"name": parts[0], "culture": parts[1], "gender": parts[2]})
    _VOICE_CACHE = (time.time(), voices)
    return voices


EDGE_VOICES: list[dict[str, str]] = [
    {"name": "en-US-AvaNeural", "gender": "Female", "accent": "American", "culture": "en-US"},
    {"name": "en-US-AndrewNeural", "gender": "Male", "accent": "American", "culture": "en-US"},
    {"name": "en-US-EmmaNeural", "gender": "Female", "accent": "American", "culture": "en-US"},
    {"name": "en-US-BrianNeural", "gender": "Male", "accent": "American", "culture": "en-US"},
    {"name": "en-US-AriaNeural", "gender": "Female", "accent": "American", "culture": "en-US"},
    {"name": "en-US-GuyNeural", "gender": "Male", "accent": "American", "culture": "en-US"},
    {"name": "en-GB-HollieNeural", "gender": "Female", "accent": "British", "culture": "en-GB"},
    {"name": "en-GB-OliverNeural", "gender": "Male", "accent": "British", "culture": "en-GB"},
    {"name": "en-AU-NatashaNeural", "gender": "Female", "accent": "Australian", "culture": "en-AU"},
    {"name": "en-AU-WilliamMultilingualNeural", "gender": "Male", "accent": "Australian", "culture": "en-AU"},
    {"name": "en-CA-ClaraNeural", "gender": "Female", "accent": "Canadian", "culture": "en-CA"},
    {"name": "en-CA-LiamNeural", "gender": "Male", "accent": "Canadian", "culture": "en-CA"},
    {"name": "en-IE-EmilyNeural", "gender": "Female", "accent": "Irish", "culture": "en-IE"},
    {"name": "en-IE-ConnorNeural", "gender": "Male", "accent": "Irish", "culture": "en-IE"},
    {"name": "en-IN-NeerjaNeural", "gender": "Female", "accent": "Indian", "culture": "en-IN"},
    {"name": "en-IN-PrabhatNeural", "gender": "Male", "accent": "Indian", "culture": "en-IN"},
    {"name": "en-NZ-MollyNeural", "gender": "Female", "accent": "New Zealand", "culture": "en-NZ"},
    {"name": "en-NZ-MitchellNeural", "gender": "Male", "accent": "New Zealand", "culture": "en-NZ"},
    {"name": "en-ZA-LeahNeural", "gender": "Female", "accent": "South African", "culture": "en-ZA"},
    {"name": "en-ZA-LukeNeural", "gender": "Male", "accent": "South African", "culture": "en-ZA"},
    {"name": "en-KE-AsiliaNeural", "gender": "Female", "accent": "Kenyan", "culture": "en-KE"},
    {"name": "en-KE-ChilembaNeural", "gender": "Male", "accent": "Kenyan", "culture": "en-KE"},
    {"name": "en-NG-EzinneNeural", "gender": "Female", "accent": "Nigerian", "culture": "en-NG"},
    {"name": "en-NG-AbeoNeural", "gender": "Male", "accent": "Nigerian", "culture": "en-NG"},
    {"name": "en-SG-LunaNeural", "gender": "Female", "accent": "Singaporean", "culture": "en-SG"},
    {"name": "en-SG-WayneNeural", "gender": "Male", "accent": "Singaporean", "culture": "en-SG"},
    {"name": "en-PH-RosaNeural", "gender": "Female", "accent": "Filipino", "culture": "en-PH"},
    {"name": "en-PH-JamesNeural", "gender": "Male", "accent": "Filipino", "culture": "en-PH"},
    {"name": "en-HK-YanNeural", "gender": "Female", "accent": "Hong Kong", "culture": "en-HK"},
    {"name": "en-HK-SamNeural", "gender": "Male", "accent": "Hong Kong", "culture": "en-HK"},
    {"name": "en-TZ-ImaniNeural", "gender": "Female", "accent": "Tanzanian", "culture": "en-TZ"},
    {"name": "en-TZ-ElimuNeural", "gender": "Male", "accent": "Tanzanian", "culture": "en-TZ"},
    {"name": "fr-FR-YvetteNeural", "gender": "Female", "accent": "French", "culture": "fr-FR"},
    {"name": "fr-FR-YvesNeural", "gender": "Male", "accent": "French", "culture": "fr-FR"},
    {"name": "de-DE-TanjaNeural", "gender": "Female", "accent": "German", "culture": "de-DE"},
    {"name": "de-DE-ChristophNeural", "gender": "Male", "accent": "German", "culture": "de-DE"},
    {"name": "es-ES-ElviraNeural", "gender": "Female", "accent": "Spanish", "culture": "es-ES"},
    {"name": "es-ES-AlvaroNeural", "gender": "Male", "accent": "Spanish", "culture": "es-ES"},
    {"name": "it-IT-IsabellaNeural", "gender": "Female", "accent": "Italian", "culture": "it-IT"},
    {"name": "it-IT-DiegoNeural", "gender": "Male", "accent": "Italian", "culture": "it-IT"},
    {"name": "ja-JP-NanamiNeural", "gender": "Female", "accent": "Japanese", "culture": "ja-JP"},
    {"name": "ja-JP-KeitaNeural", "gender": "Male", "accent": "Japanese", "culture": "ja-JP"},
    {"name": "pt-BR-FranciscaNeural", "gender": "Female", "accent": "Brazilian", "culture": "pt-BR"},
    {"name": "pt-BR-AntonioNeural", "gender": "Male", "accent": "Brazilian", "culture": "pt-BR"},
]

# Alternating accents and genders make small casts sound like different people.
EDGE_FEATURED = [
    "en-US-AvaNeural",
    "en-GB-OliverNeural",
    "en-AU-NatashaNeural",
    "en-IE-ConnorNeural",
    "en-IN-NeerjaNeural",
    "en-ZA-LukeNeural",
    "en-CA-ClaraNeural",
    "en-NZ-MitchellNeural",
    "en-NG-EzeNeural",
    "en-SG-WayneNeural",
]


def edge_available() -> bool:
    return importlib.util.find_spec("edge_tts") is not None


def list_edge_voices() -> list[dict[str, str]]:
    """Curated Edge neural voices with accent labels.

    The service changes voice inventory occasionally; these are stable, current
    multilingual/neural names. A missing name simply fails at synthesis time and
    falls back to the offline Windows voice.
    """
    out = []
    for voice in EDGE_VOICES:
        short = voice["name"].split("-", 2)[-1].replace("Neural", "").replace("Multilingual", "")
        out.append(
            {
                "id": "edge:" + voice["name"],
                "name": voice["name"],
                "provider": "edge",
                "culture": voice["culture"],
                "gender": voice["gender"],
                "accent": voice["accent"],
                "label": f"{short} · {voice['accent']} · {voice['gender']} (neural)",
            }
        )
    return out


def edge_voice_ids(english_only: bool = True) -> list[str]:
    return [
        "edge:" + v["name"]
        for v in EDGE_VOICES
        if not english_only or v["culture"].startswith("en-")
    ]


def _edge_auto_voice(character_name: str) -> str:
    """Pick a stable featured voice, alternating genders by character hash."""
    name_hash = int(hashlib.sha1((character_name or "narrator").encode("utf-8")).hexdigest()[:8], 16)
    featured = [v for v in EDGE_FEATURED if v in {x["name"] for x in EDGE_VOICES}]
    if not featured:
        featured = [v["name"] for v in EDGE_VOICES if v["culture"].startswith("en-")]
    return "edge:" + featured[name_hash % len(featured)]


def synthesize_edge(
    text: str,
    out_wav: str | Path,
    *,
    voice: str,
    rate: int = 0,
    pitch: int = 0,
) -> None:
    """Neural online voice (Microsoft Edge read-aloud). Internet required."""
    import asyncio
    import tempfile

    import edge_tts

    out_path = Path(out_wav).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rate = max(-10, min(10, int(rate)))
    pitch = max(-10, min(10, int(pitch)))
    short = voice[5:] if voice.startswith("edge:") else voice
    rate_pct = f"{rate * 5:+d}%"
    pitch_hz = f"{pitch * 5:+d}Hz"
    fd, tmp_name = tempfile.mkstemp(prefix="edge_", suffix=".mp3", dir=str(out_path.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        communicate = edge_tts.Communicate(text, short, rate=rate_pct, pitch=pitch_hz)
        asyncio.run(communicate.save(str(tmp)))
        if not tmp.exists() or tmp.stat().st_size < 500:
            raise RuntimeError("Edge TTS returned empty audio.")
        media.to_wav(tmp, out_path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
    if not out_path.exists() or out_path.stat().st_size < 100:
        raise RuntimeError("Edge TTS conversion produced no WAV.")


def _pick_voice(character: dict[str, Any], voices: list[dict[str, str]]) -> tuple[str, list[str]]:
    warnings: list[str] = []
    if not voices:
        return "", ["No Windows voices available."]
    requested = (character.get("voice") or "").strip()
    names = [v["name"] for v in voices]
    if requested and requested in names:
        return requested, warnings
    if requested:
        # allow partial / case-insensitive matching
        for name in names:
            if requested.lower() in name.lower():
                return name, warnings
        warnings.append(f"Voice '{requested}' not installed; picked another.")
    name_hash = int(hashlib.sha1((character.get("name") or "narrator").encode("utf-8")).hexdigest()[:8], 16)
    return names[name_hash % len(names)], warnings


def synthesize_windows_sapi(
    text: str,
    out_wav: str | Path,
    *,
    voice: str = "",
    rate: int = 0,
    pitch: int = 0,
) -> None:
    out_path = Path(out_wav).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Clamp rates to SAPI's -10..10 range.
    rate = max(-10, min(10, int(rate)))
    pitch = max(-10, min(10, int(pitch)))
    pitch_attr = f"{pitch * 8:+d}%" if pitch else "+0%"
    script = r"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
  try { $s.SelectVoice($env:PC_VOICE) } catch {}
  $s.Rate = [int]$env:PC_RATE
  $s.SetOutputToWaveFile($env:PC_OUT)
  $text = $env:PC_TEXT
  $escaped = [System.Security.SecurityElement]::Escape($text)
  $ssml = '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="en-US"><prosody pitch="' + $env:PC_PITCH + '" rate="+0%">' + $escaped + '</prosody></speak>'
  try { $s.SpeakSsml($ssml) } catch { $s.Speak($text) }
} finally { $s.Dispose() }
"""
    _ps(
        script,
        env={
            "PC_VOICE": voice or "",
            "PC_RATE": str(rate),
            "PC_PITCH": pitch_attr,
            "PC_OUT": str(out_path),
            "PC_TEXT": text,
        },
        timeout=180,
    )
    if not out_path.exists() or out_path.stat().st_size < 100:
        raise RuntimeError("Windows TTS produced no audio.")


_PIPER_CACHE: dict[str, Any] = {}


def _model_path(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / path
    return path


def _synthesize_piper_python(text: str, out_path: Path, model_path: Path, rate: int) -> bool:
    """Use the maintained piper-tts package when it is installed.

    The old standalone piper.exe build crashes on some Windows/espeak builds
    with '"aɪ" is not a single codepoint'. The Python package ships its own
    espeak data and works around that.
    """
    try:
        try:
            from piper_tts import PiperVoice, SynthesisConfig  # type: ignore
        except ImportError:
            from piper import PiperVoice, SynthesisConfig  # type: ignore
    except Exception:
        return False
    key = str(model_path)
    try:
        voice = _PIPER_CACHE.get(key)
        if voice is None:
            voice = PiperVoice.load(str(model_path))
            _PIPER_CACHE[key] = voice
        speed = 1.0 + max(-10, min(10, int(rate))) * 0.04
        config = SynthesisConfig(length_scale=round(1.0 / speed, 3))
        with wave.open(str(out_path), "wb") as wf:
            voice.synthesize_wav(text, wf, syn_config=config)
        return out_path.exists() and out_path.stat().st_size > 100
    except Exception:
        return False


def synthesize_piper(
    text: str,
    out_wav: str | Path,
    *,
    bin_path: str,
    model_path: str,
    rate: int = 0,
) -> None:
    model = _model_path(model_path)
    if not model.is_file():
        raise RuntimeError(f"Piper voice model not found: {model}")
    out_path = Path(out_wav).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if _synthesize_piper_python(text, out_path, model, rate):
        return
    exe = bin_path
    if not exe or not Path(exe).exists():
        found = shutil.which(exe) if exe else None
        if not found:
            raise RuntimeError(
                "Piper Python runtime is unavailable and no piper binary is configured. "
                "Install piper-tts or set models.piper_bin."
            )
        exe = found
    proc = run_cmd(
        [exe, "-m", str(model), "-f", str(out_path)],
        input_bytes=text.encode("utf-8"),
        timeout=300,
    )
    if not out_path.exists() or out_path.stat().st_size < 100:
        raise RuntimeError(f"Piper produced no audio. {proc.stderr.decode('utf-8', 'replace')[-500:]}")


KOKORO_VOICES: list[dict[str, str]] = [
    {"name": "af_heart", "gender": "Female", "accent": "American", "lang": "en-us"},
    {"name": "af_bella", "gender": "Female", "accent": "American", "lang": "en-us"},
    {"name": "af_nicole", "gender": "Female", "accent": "American", "lang": "en-us"},
    {"name": "af_sarah", "gender": "Female", "accent": "American", "lang": "en-us"},
    {"name": "af_sky", "gender": "Female", "accent": "American", "lang": "en-us"},
    {"name": "am_adam", "gender": "Male", "accent": "American", "lang": "en-us"},
    {"name": "am_michael", "gender": "Male", "accent": "American", "lang": "en-us"},
    {"name": "am_onyx", "gender": "Male", "accent": "American", "lang": "en-us"},
    {"name": "bf_emma", "gender": "Female", "accent": "British", "lang": "en-gb"},
    {"name": "bf_isabella", "gender": "Female", "accent": "British", "lang": "en-gb"},
    {"name": "bf_alice", "gender": "Female", "accent": "British", "lang": "en-gb"},
    {"name": "bm_george", "gender": "Male", "accent": "British", "lang": "en-gb"},
    {"name": "bm_lewis", "gender": "Male", "accent": "British", "lang": "en-gb"},
    {"name": "bm_daniel", "gender": "Male", "accent": "British", "lang": "en-gb"},
    {"name": "ef_dora", "gender": "Female", "accent": "Spanish", "lang": "es"},
    {"name": "em_alex", "gender": "Male", "accent": "Spanish", "lang": "es"},
    {"name": "ff_siwis", "gender": "Female", "accent": "French", "lang": "fr-fr"},
    {"name": "if_sara", "gender": "Female", "accent": "Italian", "lang": "it"},
    {"name": "im_nicola", "gender": "Male", "accent": "Italian", "lang": "it"},
    {"name": "pf_dora", "gender": "Female", "accent": "Brazilian", "lang": "pt-br"},
    {"name": "pm_alex", "gender": "Male", "accent": "Brazilian", "lang": "pt-br"},
    {"name": "jf_alpha", "gender": "Female", "accent": "Japanese", "lang": "ja"},
    {"name": "jm_kumo", "gender": "Male", "accent": "Japanese", "lang": "ja"},
]

_KOKORO_CACHE: dict[tuple[str, str], Any] = {}


def kokoro_voice_ids() -> list[str]:
    return ["kokoro:" + v["name"] for v in KOKORO_VOICES]


def list_kokoro_voices() -> list[dict[str, str]]:
    return [
        {
            "id": "kokoro:" + v["name"],
            "name": v["name"],
            "provider": "kokoro",
            "culture": v["lang"],
            "gender": v["gender"],
            "accent": v["accent"],
            "label": f"{v['name'].split('_')[-1].title()} · {v['accent']} · {v['gender']} (Kokoro)",
        }
        for v in KOKORO_VOICES
    ]


def _kokoro_lang(voice: str) -> str:
    short = voice.split(":", 1)[-1]
    for v in KOKORO_VOICES:
        if v["name"] == short:
            return v["lang"]
    return "en-us"


def synthesize_kokoro(
    text: str,
    out_wav: str | Path,
    *,
    model_path: str,
    voices_path: str,
    voice: str,
    rate: int = 0,
) -> None:
    """Offline Kokoro-82M neural TTS (ONNX, CPU)."""
    from kokoro_onnx import Kokoro
    import soundfile as sf

    model = Path(model_path).expanduser()
    voices = Path(voices_path).expanduser()
    if not model.is_file() or not voices.is_file():
        raise RuntimeError("Kokoro model files are missing. Use Settings → Model downloads.")
    key = (str(model), str(voices))
    kokoro = _KOKORO_CACHE.get(key)
    if kokoro is None:
        kokoro = Kokoro(str(model), str(voices))
        _KOKORO_CACHE[key] = kokoro
    short = voice.split(":", 1)[-1]
    speed = round(1.0 + max(-10, min(10, int(rate))) * 0.04, 3)
    samples, sample_rate = kokoro.create(text, voice=short, speed=speed, lang=_kokoro_lang(voice))
    out_path = Path(out_wav).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), samples, sample_rate, subtype="PCM_16")
    if not out_path.exists() or out_path.stat().st_size < 100:
        raise RuntimeError("Kokoro produced no audio.")


def synthesize(
    text: str,
    out_wav: str | Path,
    *,
    model_id: str,
    character: dict[str, Any],
    settings: dict[str, Any],
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate one line of speech and return metadata (duration, chosen voice...)."""
    overrides = overrides or {}
    rate = int(overrides.get("rate", character.get("rate", 0)) or 0)
    pitch = int(overrides.get("pitch", character.get("pitch", 0)) or 0)
    voice = str(overrides.get("voice", character.get("voice", "")) or "")
    warnings: list[str] = []
    used_voice = ""
    edge_voice = voice if voice.startswith("edge:") else ""
    use_edge = model_id == "edge-tts" or bool(edge_voice)
    if use_edge and not edge_available():
        warnings.append("Edge neural voices need the edge-tts package; used an offline voice instead.")
        use_edge = False
    if use_edge:
        chosen = edge_voice or _edge_auto_voice(str(character.get("name") or ""))
        try:
            synthesize_edge(text, out_wav, voice=chosen, rate=rate, pitch=pitch)
            used_voice = chosen
        except Exception as exc:  # noqa: BLE001 - online voices must not kill an offline run
            warnings.append(f"Edge neural voice failed ({type(exc).__name__}); used an offline voice instead.")
            use_edge = False
    if use_edge:
        pass
    elif model_id == "kokoro" or voice.startswith("kokoro:"):
        model_path = str(settings.get("kokoro_onnx") or "models/kokoro/kokoro-v1.0.onnx")
        voices_path = str(settings.get("kokoro_voices") or "models/kokoro/voices-v1.0.bin")
        if voice.startswith("kokoro:"):
            chosen = voice
        else:
            name_hash = int(hashlib.sha1(str(character.get("name") or "narrator").encode("utf-8")).hexdigest()[:8], 16)
            chosen = kokoro_voice_ids()[name_hash % len(kokoro_voice_ids())]
        synthesize_kokoro(text, out_wav, model_path=model_path, voices_path=voices_path, voice=chosen, rate=rate)
        used_voice = chosen
    elif model_id == "windows-sapi" or model_id == "edge-tts" or bool(edge_voice):
        voices = list_windows_voices()
        chosen, w = _pick_voice({**character, "voice": "" if voice.startswith(("edge:", "kokoro:")) else voice}, voices)
        warnings.extend(w)
        synthesize_windows_sapi(text, out_wav, voice=chosen, rate=rate, pitch=pitch)
        used_voice = chosen
    elif model_id == "command":
        template = str(settings.get("tts_command") or "").strip()
        if not template:
            raise RuntimeError("Custom TTS is not configured. Set models.tts_command in config.json.")
        import subprocess
        import tempfile

        fd, text_name = tempfile.mkstemp(prefix="lpc_tts_", suffix=".txt")
        os.close(fd)
        text_path = Path(text_name)
        text_path.write_text(text, encoding="utf-8")
        out_path = Path(out_wav).resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = (
            template.replace("{text_file}", str(text_path))
            .replace("{out}", str(out_path))
            .replace("{voice}", voice)
            .replace("{rate}", str(rate))
            .replace("{pitch}", str(pitch))
        )
        try:
            kwargs: dict[str, Any] = {}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(cmd, shell=True, capture_output=True, timeout=600, **kwargs)
        finally:
            text_path.unlink(missing_ok=True)
        if proc.returncode != 0 or not out_path.exists():
            tail = (proc.stderr or proc.stdout).decode("utf-8", "replace")[-800:]
            raise RuntimeError(f"Custom TTS failed: {tail}")
        used_voice = voice or "custom"
    elif model_id == "piper":
        bin_path = settings.get("piper_bin") or ""
        model_path = voice if voice and _model_path(voice).is_file() else (settings.get("piper_model") or "")
        if not model_path:
            raise RuntimeError("Piper is not configured. Download the Piper model or set models.piper_model in config.json.")
        synthesize_piper(text, out_wav, bin_path=bin_path, model_path=model_path, rate=rate)
        used_voice = Path(model_path).name
    else:
        raise RuntimeError(f"Unsupported TTS model: {model_id}")
    seconds = media.wav_duration(out_wav)
    return {"voice": used_voice, "rate": rate, "pitch": pitch, "seconds": seconds, "characters": len(text), "warnings": warnings}
