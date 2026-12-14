# LowPoly Continuum

A local, free continuation-video studio for **23–30 second clips in whatever style you write**.

Write a script on `localhost`, generate short character segments, carry the **last frame** of each clip into the next one, add **character voices**, **lip-sync**, and stitch the result. The UI shows the whole workflow, pauses for human review, and tracks a token/compute counter across a switchable local model pool.

> Runs on Windows, macOS and Linux. The built-in procedural renderer needs **no GPU and no model downloads**. Real AI video is optional and plugs into a local ComfyUI instance (LTX-Video / Wan 2.2) or any command-line generator.

---

## What it does

- **23–30s continuation pipeline** — short segments chained through extracted last frames.
- **Your style, your prompt** — an optional style bible + negative prompt you control. Nothing is injected by default; leave the fields blank to send exactly your scene and dialogue.
- **Script-first UI** — type character lines directly in the browser (`MARA: ...`).
- **Character voices** — Kokoro-82M neural voices (offline, CPU), Edge neural accents (online), Windows SAPI offline, Piper optional. Per-character voice/rate/pitch.
- **Lip-sync** — Wav2Lip adapter plus a procedural mouth-sync demo and an audio-only fallback.
- **Human review gates** — pause after voice generation and after every clip. Edit prompts, seeds, text and voices, then regenerate or approve.
- **Live workflow UI** — stepper, segment timeline, previews, boundary QA scores, logs.
- **AI console side panel** — optional logs / usage / model availability drawer.
- **Your settings win** — pick a GPU preset or type exact width, height, fps and segment length. The UI shows the effective render before you start; the app does not inject a style or medium.
- **Model pool + token counter** — OpenCode-style switchable models with availability, optional quotas and auto-fallback.
- **GitHub-ready** — no Node build step, no cloud account, no telemetry.

---

## Quick start

### Windows

```powershell
git clone https://github.com/noddingmonkeys/lowpoly-continuum.git
cd lowpoly-continuum
.\run.ps1
```

### macOS / Linux

```bash
git clone https://github.com/noddingmonkeys/lowpoly-continuum.git
cd lowpoly-continuum
chmod +x run.sh
./run.sh
```

Open **http://127.0.0.1:8765**.

The launcher creates `.venv` and installs the small runtime (`Pillow`, `imageio-ffmpeg` with a bundled ffmpeg binary, and the optional CPU voice packages), then starts the local web app. No model weights are bundled in git.

### Manual start

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m app.server
```

### First run (no model downloads)

Choose **Procedural demo (placeholder)** as the video model and **Windows SAPI** as the voice model. This produces a complete, voiced, mouth-animated 23–30s clip and exercises the whole pipeline:

```
plan → voice → continuation render → stitch → QA/export
```

The demo renderer is clearly labelled as a placeholder. It is useful for testing timing, review gates, stitching, counters and the UI before downloading a multi-GB model.

---

## Real local AI video (optional)

The app does not bundle model weights. It drives a **running ComfyUI** instance through its HTTP API, so the heavy model can live in ComfyUI's `models/` folder and be swapped independently.

1. Install [ComfyUI](https://github.com/comfyanonymous/ComfyUI).
2. Add an image-to-video model. See **[docs/MODELS.md](docs/MODELS.md)** for 4 / 6 / 8 / 12 GB suggestions.
3. Start ComfyUI with low-VRAM flags, e.g.:

   ```bat
   python main.py --lowvram --reserve-vram 1
   ```

4. In LowPoly Continuum open **Settings → Model paths**, set:
   - **ComfyUI URL** (default `http://127.0.0.1:8188`)
   - **ComfyUI API workflow** (default `workflows/ltx_i2v_api.template.json`)
5. Refresh the model pool. `ComfyUI · LTX / Wan I2V` should turn green.
6. Select it as the video model. Keep **Wav2Lip** (or the mux fallback) for lip-sync.

### How the workflow template works

`workflows/ltx_i2v_api.template.json` is an **API-format** ComfyUI graph. Export your own graph with **Save → Export (API)**, then replace values with tokens:

| Token | Meaning |
|---|---|
| `{{IMAGE}}` | uploaded continuation frame |
| `{{PROMPT}}` | style bible + segment prompt |
| `{{NEGATIVE}}` | negative prompt |
| `{{SEED}}` | per-segment seed |
| `{{WIDTH}}`, `{{HEIGHT}}` | scaled resolution |
| `{{FRAMES}}` | quantized frame count (8n+1) |
| `{{FPS}}` | frame rate |
| `{{SECONDS}}` | requested seconds |

The adapter uploads the frame, submits `/prompt`, polls `/history/{prompt_id}`, downloads the output and transcodes it to MP4.

If you use a different generator, set **Custom video command** in Settings. Available placeholders:

```
{image} {prompt} {negative} {out} {seconds} {frames} {width} {height} {fps} {seed}
```

---

## Voices

The cast editor lets you mix providers per character: a British Kokoro voice for one character and an Irish Edge voice for another.

### Kokoro-82M (default once downloaded, offline, CPU)

High-quality neural voices with **no GPU and no PyTorch**. Open **AI console → Models → Kokoro → Download** (about 340 MB). It ships American, British, Spanish, French, Italian, Portuguese and Japanese voices.

Kokoro is the best local choice on this laptop: Intel Iris Xe, CPU only. It generates a line in well under a second.

### Edge neural (online, many accents)

`edge-tts` is installed by the launcher. It provides free Microsoft neural voices with American, British, Australian, Canadian, Irish, Indian, New Zealand, South African, Kenyan, Nigerian, Singaporean, Filipino and Hong Kong accents. Select **Edge neural · online accents** as the voice model, or pick an `Edge` voice for one character.

Internet is required. If the service is unreachable, that line automatically falls back to an offline Windows voice and shows a warning.

### Windows SAPI (offline fallback)

Uses the voices already installed in Windows. Pick a voice per character in the cast editor. Rate and pitch create distinct performances.

Add more voices in **Windows Settings → Time & language → Speech**.

### Piper (optional, offline, CPU)

Open **AI console → Models → Piper → Download** (about 90 MB). It installs the `piper-tts` Python runtime and a British Alba voice, no GPU needed. If you already have your own Piper voice, set `piper_model` in **Settings → Model paths** to the `.onnx` file; the app uses its Python runtime first and falls back to `piper_bin` if you have one.

### Custom local TTS

Any CLI can be plugged in through `models.tts_command`:

```
mytts --text {text_file} --out {out} --voice {voice}
```

Placeholders: `{text_file}` `{out}` `{voice}` `{rate}` `{pitch}`. This is the escape hatch for XTTS, F5-TTS, StyleTTS2 or a Kokoro-FastAPI CLI.

---

## The 23–30s continuation workflow

1. **Plan** — parse the script, split long lines, create a timed segment map.
2. **Voice** — synthesize each line, pad a small tail, measure real duration, add silent hold segments to reach the target.
3. **Review voice** (optional) — listen, change voices, edit lines, re-run all voices.
4. **Continuation render** — for each segment:
   - generate from the previous **last frame** (the first clip uses a generated low-poly keyframe or your uploaded reference),
   - check the first-frame similarity against the reference,
   - optionally retry with a new seed,
   - lip-sync / mux the line,
   - extract the new last frame,
   - pause for human review if enabled.
5. **Stitch** — concatenate all segments with consistent fps/audio.
6. **QA & export** — final duration, resolution, boundary scores, warnings, thumbnail, `final/final.mp4`.

Every artifact is stored under `projects/<scene-id>/`:

```
project.json      script, characters, segments, steps, logs, usage
audio/            per-line WAVs (silence for holds)
frames/           first/last continuation frames + thumbnails
segments/         base and lip-synced MP4s
work/             stitched MP4
final/            final.mp4 + thumbnail
reference/        keyframe or uploaded reference
```

---

## VRAM / GPU scaling

Open **Settings → Hardware scaling** or the hardware card in the new-scene modal.

| Preset | VRAM | Default render | Segments |
|---|---|---|---|
| Potato | 4 GB | 512×288 @ 12 fps | 4 s |
| Laptop | 6 GB | 640×360 @ 16 fps | 5 s |
| Mid | 8 GB | 854×480 @ 20 fps | 5 s |
| High | 12 GB | 1280×720 @ 24 fps | 6 s |
| Ultra | 16 GB+ | 1280×720 @ 24 fps | 8 s |

Quality (`low / balanced / high`), aspect ratio and VRAM can be overridden. Auto-detection uses `nvidia-smi`, then a Windows CIM fallback. Windows often caps reported VRAM, so the override matters on 8 GB+ laptop cards.

Scaling affects:
- output width/height and fps,
- max safe segment length (and therefore the number of continuation joins),
- procedural demo detail/quality,
- ComfyUI `{{WIDTH}} {{HEIGHT}} {{FRAMES}} {{FPS}}` values.

---

## Human control during a run

The review gates are intentionally not “fire and forget”:

- **Voice pause** — every line is listed with its audio. Change a voice, edit text, regenerate one line, re-run the whole cast, then approve.
- **Clip pause** — preview the rendered segment. Edit the visual prompt or seed and press **Regenerate this clip**, or approve and continue.
- A failed clip is not fatal when clip review is enabled: fix the prompt/seed and retry from the same continuation frame.
- Model choices, review toggles and the script can be changed between runs. The **AI console** shows every decision and fallback.

---

## Model pool, quotas and token counter

`models.json` defines video, voice and lip-sync models. Each entry has availability checks, an `auto_order`, optional install hint and an optional quota:

```json
"quota": { "field": "requests", "limit": 100 }
```

- “Auto” picks the first available model in `auto_order`.
- A requested model that is offline or out of quota triggers a logged fallback.
- Local models are unlimited; add quotas to cloud/free-pool adapters if you connect them.
- The counter tracks **token-equivalents** for text plus real **compute units**: TTS characters/seconds, video seconds/frames, lip-sync seconds, wall-clock computation and per-model requests.

Local diffusion does not consume LLM tokens. The counter deliberately mirrors an LLM usage dashboard so the same UI can host free/cloud models later.

---

## Project layout

```
app/
  server.py          stdlib HTTP server + JSON API + file serving
  pipeline.py        orchestration, review gates, continuation loop
  projects.py        project store and persistence
  scriptparse.py     script → characters → timed lines
  hardware.py        VRAM presets → render scaling
  registry.py        model availability, auto-fallback, quotas
  usage.py           token/compute counter
  tts.py             Windows SAPI + Kokoro + Edge + Piper
  demo.py            procedural low-poly renderer (no GPU)
  media.py           ffmpeg frame extraction, concat, mux, QA
  adapters/
    video.py         procedural / ComfyUI / custom command
    lipsync.py       procedural / Wav2Lip / custom / mux
    comfyui.py       ComfyUI HTTP client + tokenized workflows
  static/            vanilla HTML/CSS/JS UI
workflows/           tokenized ComfyUI API graph
docs/                model + workflow notes
samples/             example scripts
tests/               stdlib unittest suite
```

No Node, no build step, no database. State is JSON on disk.

---

## API (short)

The UI uses the same API; useful for automation.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/api/config` | hardware, effective render, style, paths |
| `GET` | `/api/models` | model pool + availability |
| `GET` | `/api/voices` | installed Windows voices |
| `POST` | `/api/estimate` | parse script / estimate duration |
| `POST` | `/api/projects` | create scene |
| `GET` | `/api/projects/{id}` | full project state |
| `POST` | `/api/projects/{id}/run` | start pipeline |
| `POST` | `/api/projects/{id}/cancel` | stop after current step |
| `POST` | `/api/projects/{id}/review` | `approve` / `retry` / `cancel` |
| `POST` | `/api/projects/{id}/segments/{n}/voice` | regenerate one line |
| `PATCH` | `/api/projects/{id}/segments/{n}` | edit prompt/seed/text |
| `POST` | `/api/tts/preview` | preview a voice |
| `POST` | `/api/settings/hardware` | save VRAM/profile |
| `POST` | `/api/settings/models` | save model paths |

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| `ffmpeg was not found` | `pip install -r requirements.txt` (imageio-ffmpeg) or install ffmpeg on PATH. |
| ComfyUI model is “offline” | Start ComfyUI; verify `http://127.0.0.1:8188`; press Refresh availability. |
| ComfyUI rejects the workflow | Export an **API-format** graph and fix model filenames. |
| VRAM OOM | Lower preset, lower quality, shorten segments, add `--lowvram --reserve-vram 1` to ComfyUI. |
| Lip-sync has no effect | Select Wav2Lip (configured) or the procedural demo; “Audio mux only” deliberately does not move the mouth. |
| Boundary score low | Reduce motion at the start of the prompt, retry with a new seed, or shorten the segment. |
| Output is over 30s | Shorten the script or target; the app won’t cut human dialogue silently. |
| Windows reports 4 GB on an 8 GB card | Override VRAM manually in Settings. |

---

## Limitations, honestly

- **4 GB is tight.** The built-in demo and Wav2Lip fit easily; real video diffusion needs a small/quantized model, 480p, offload and patience.
- **Continuation is not a native “extend” API.** Last-frame chaining can drift over many segments; the style lock, fixed reference, boundary QA and per-segment retry are the mitigations.
- **Lip-sync on stylized faces** is harder than on real faces. Use a clear front-facing keyframe and keep the mouth large.
- **This repo does not ship model weights.** ComfyUI, LTX, Wan, Wav2Lip and Piper have their own licences; check them for your use.
- **Not real-time.** Expect minutes per segment on low-end hardware.

---

## Publishing to GitHub

```bash
git init
git add .
git commit -m "LowPoly Continuum: local 23-30s continuation video studio"
gh repo create lowpoly-continuum --public --source=. --remote=origin --push
```

Without the GitHub CLI, create an empty repo in the browser and run:

```bash
git remote add origin https://github.com/<you>/lowpoly-continuum.git
git branch -M main
git push -u origin main
```

---

## License

MIT. See [LICENSE](LICENSE).
