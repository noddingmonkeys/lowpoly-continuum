# Local model guide (4–8 GB and up)

LowPoly Continuum does not download or redistribute weights. It talks to tools you already have. This page is a practical map, not a benchmark.

## The short version

| Your GPU | Video path | Lip-sync | Voice |
|---|---|---|---|
| 4 GB laptop | Small/quantized I2V at 512×288. Wan 2.2 5B with offload or a 4 GB-class Wan 2.2 GGUF workflow; keep 4s segments | Wav2Lip | Kokoro or SAPI |
| 6 GB laptop | LTX-Video 2B or Wan 2.2 5B at 640×360, 5s segments | Wav2Lip | Kokoro, Piper or SAPI |
| 8 GB laptop | Wan 2.2 TI2V-5B / LTX distilled at 854×480, 5s segments | Wav2Lip | Kokoro, Piper or SAPI |
| 12 GB+ | Wan 2.2 14B GGUF/FP8, LTX-2 distilled at 720p, 6–8s segments | Wav2Lip or better | Kokoro, Piper or Edge |

Low VRAM is mostly about **what fits in VRAM at once**. Always start ComfyUI with `--lowvram --reserve-vram 1`, close games/browser tabs, and let the app send 8n+1 frame counts.

---

## 1. ComfyUI (video)

1. Install ComfyUI.
2. Install the needed model files into `ComfyUI/models/...`.
3. Start it:

   ```bat
   python main.py --lowvram --reserve-vram 1
   ```

4. Export an image-to-video graph as **API format** (Save → Export (API)).
5. Replace values with the tokens below. Keep only nodes required for generation.

### Bundled template

`workflows/ltx_i2v_api.template.json` targets **LTX-Video 2B 0.9.5**.

Expected files:

| File | ComfyUI folder |
|---|---|
| `ltx-video-2b-v0.9.5.safetensors` | `models/checkpoints/` |
| `t5xxl_fp16.safetensors` (or a GGUF/fp8 variant) | `models/text_encoders/` (or `clip/`, depending on version) |

If your filenames differ, edit `38.inputs.clip_name` and `44.inputs.ckpt_name` in the template. If a node class is missing, update ComfyUI and install the LTXVideo nodes via ComfyUI Manager.

For Wan 2.2, the graph is different (`WanImageToVideo`, `CLIPLoader`, `VAELoader`, …). Export your working Wan I2V API graph and add the tokens. The adapter is model-agnostic.

### Token reference

Any string in the workflow JSON can contain:

```
{{IMAGE}}     uploaded continuation frame filename
{{PROMPT}}    locked style bible + segment action
{{NEGATIVE}}  negative prompt
{{SEED}}      per-segment seed (changes on retry)
{{WIDTH}}     scaled width
{{HEIGHT}}    scaled height
{{FRAMES}}    8n+1 frame count
{{FPS}}       frame rate
{{SECONDS}}   requested duration
```

Example edits for a Wan-style graph:

```json
"1":  { "class_type": "LoadImage", "inputs": { "image": "{{IMAGE}}" } },
"10": { "class_type": "CLIPTextEncode", "inputs": { "text": "{{PROMPT}}", "clip": ["4", 0] } },
"11": { "class_type": "CLIPTextEncode", "inputs": { "text": "{{NEGATIVE}}", "clip": ["4", 0] } },
"12": { "class_type": "WanImageToVideo", "inputs": { "width": "{{WIDTH}}", "height": "{{HEIGHT}}", "length": "{{FRAMES}}", "...": "..." } },
"13": { "class_type": "KSampler", "inputs": { "seed": "{{SEED}}", "...": "..." } }
```

### Prompt tips

- **Nothing is injected by default.** The style bible and negative prompt start empty; whatever you write is sent as-is, so you can ask for low-poly, anime, live action, painterly, whatever you want.
- If you do fill in a style bible, keep it short and concrete and repeat it consistently across segments.
- Continuation prompts should describe **only what changes next**. Big new actions at the start of a segment cause boundary pops.
- For LTX `LTXVImgToVideo.strength`, higher means **more adherence / less motion**. Values around `0.5–0.65` work for continuation; `1.0` can freeze the shot.
- If you use a different model, keep the same principle: anchor to the first frame, keep motion restrained.

### VRAM troubleshooting

| Problem | Try |
|---|---|
| OOM on load | `--lowvram --reserve-vram 1`; choose a smaller/quantized checkpoint; 480p or lower |
| OOM while sampling | Lower `{{WIDTH}}`/`{{HEIGHT}}`, lower preset, shorter segments |
| Very slow | Use a distilled / few-step model or LoRA; close other GPU apps |
| ComfyUI crashes after a clip | Restart ComfyUI between runs (known on some 4–6 GB setups) |
| Output is an image sequence | The adapter downloads frames and encodes them with ffmpeg automatically |

---

## 2. Windows SAPI (voice, offline fallback)

Built into Windows, no downloads. List voices from the UI's **Cast editor → Refresh voices**.

- Add more voices in **Settings → Time & language → Speech → Manage voices**.
- Character `rate` is SAPI rate (−10…10); `pitch` is applied through SSML prosody.
- If a requested voice is missing, the app picks a deterministic installed voice and logs a warning.

---

## 3. Kokoro-82M, Edge, and Piper (voice)

- **Kokoro-82M** — open **AI console → Models → Kokoro → Download** (about 340 MB). Offline, CPU-only, no PyTorch. Best quality per second on a laptop.
- **Edge neural** — `pip install edge-tts`, then pick **Edge neural · online accents**. Free Microsoft neural voices with many accents; needs internet, falls back to an offline Windows voice automatically.
- **Piper** — open **AI console → Models → Piper → Download** (about 90 MB). Installs the `piper-tts` Python runtime (CPU) plus a British Alba voice. Set `models.piper_model` manually if you prefer another `.onnx` voice.

The model pool's auto order prefers Kokoro, then Windows SAPI. Everything can be overridden per project or per character in the cast editor.

---

## 4. Wav2Lip (lip-sync, recommended on 4–8 GB)

1. Clone Wav2Lip:

   ```bash
   git clone https://github.com/Rudrabha/Wav2Lip.git
   ```

2. Follow its README to install its Python requirements (PyTorch, OpenCV, face detection).
3. Download `wav2lip_gan.pth` (and the S3FD face detector weights required by that repo) into the expected locations.
4. In **Settings → Model paths** set:
   - Wav2Lip folder → the cloned folder containing `inference.py`
   - Wav2Lip checkpoint → `.../checkpoints/wav2lip_gan.pth`

5. Refresh models. Select **Wav2Lip** as lip-sync.

The adapter runs `inference.py --face <segment> --audio <line> --outfile <tmp>` and then muxes the audio cleanly.

### Stylized low-poly faces

Wav2Lip expects visible faces. To get useful results:

- keep the character front-facing and reasonably large in frame,
- avoid extreme head turns in that segment's prompt,
- keep lighting stable,
- if the mouth looks odd, retry that segment with a lower-motion prompt or different seed.

Other lip-sync tools (MuseTalk, SadTalker, LatentSync, or a ComfyUI node) can be wired through **Custom lip-sync command**:

```
python your_lipsync.py --video {video} --audio {audio} --out {out}
```

The command must create `{out}` as an MP4.

---

## 5. Custom video command

For any local generator that isn't ComfyUI, set `video_command` in Settings:

```
python my_generator.py --image "{image}" --prompt "{prompt}" --negative "{negative}" --seconds {seconds} --frames {frames} --width {width} --height {height} --fps {fps} --seed {seed} --out "{out}"
```

The app waits for the command, checks that `{out}` exists and treats it as the base segment before lip-sync.

---

## Licences

Check every model and tool you install:

- ComfyUI — GPL-3.0
- LTX-Video — LTX licence (check commercial terms)
- Wan 2.2 — Apache-2.0 (check variant/licence file)
- Wav2Lip — research/non-commercial restrictions in the upstream repo; check before commercial use
- Piper — MIT (voices have their own licences)
- Windows SAPI voices — Microsoft licence terms
