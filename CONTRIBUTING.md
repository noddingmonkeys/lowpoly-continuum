# Contributing

Thanks for helping make local continuation-video generation less painful.

## Ground rules

- Keep the default install **dependency-light**: the UI/server and procedural demo must run with only `Pillow` + `imageio-ffmpeg`.
- Real AI backends are adapters. Do not hard-code a model/version into the orchestrator.
- Never silently degrade lip-sync or truncate dialogue. Log it and surface it in the UI.
- Test with the built-in demo before requiring a GPU.

## Development

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m app.server
```

Run tests:

```bash
python -m unittest discover -s tests -v
```

## Adding a video backend

1. Add a new entry to `models.json` under `video`.
2. Implement the call in `app/adapters/video.py` (or a new module).
3. Return metadata including `frames`/`seconds` when known.
4. Make availability checkable without loading weights.
5. Record usage with `UsageTracker.add_video`.

## Adding a lip-sync backend

Same idea in `app/adapters/lipsync.py`: input `{base}` + `{audio}` -> `{out}` MP4. The orchestrator will fall back to audio mux if your adapter raises, and it logs the failure.

## Pull requests

- Keep changes scoped.
- Include a short test or a manual verification note.
- Do not commit generated `projects/`, `config.json`, `usage.json`, model weights or media.
