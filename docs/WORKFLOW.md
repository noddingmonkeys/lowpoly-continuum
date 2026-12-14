# Continuation workflow notes

## Why continuation frames?

A 23–30s clip is long for one local diffusion pass, especially on 4–8 GB. Splitting it into 4–6s segments keeps every pass inside a practical VRAM/time budget. The **last clean frame** of segment N is the first frame condition for segment N+1, so the next clip starts where the last one ended.

```
keyframe ─▶ seg 1 ─▶ last frame ─▶ seg 2 ─▶ last frame ─▶ … ─▶ seg N
                                                              │
                                                       stitch + audio
```

The app also extracts the **first frame** of each generated segment and compares it with the reference frame. This is the **boundary QA score**. A low score triggers a logged warning and, if retries remain, a new seed.

## Why per-segment lip-sync?

Applying lip-sync to each short segment with only that line's audio is more stable than lip-syncing a 30s file:

- each segment's mouth matches its own line,
- a bad line can be re-voiced and re-rendered without redoing the film,
- the last frame already includes the lip-sync result, so the next continuation sees it,
- Wav2Lip stays fast on small clips.

When lip-sync is unavailable, the app falls back to audio mux and records a warning — it never silently claims the mouth moved.

## Review gates

The pipeline is a state machine persisted in `projects/<id>/project.json`.

```
pending ─▶ running ─▶ waiting_review ─▶ running ─▶ completed
                  └─▶ failed / cancelled
```

At a review gate the worker thread blocks on a condition variable. The UI sends one of:

- `approve` — continue.
- `retry` — apply overrides (prompt, seed, optionally text) and re-run the current segment/voice pass.
- `cancel` — stop cleanly.

Review pauses can be disabled per project (auto mode), but the default is to pause after voice generation and after each clip.

## Human-editable points

| Stage | Editable in UI | Effect |
|---|---|---|
| Script | New scene, Script modal, Edit setup | Re-planned on the next run |
| Cast | Cast modal, voice review | Voice, rate, pitch; re-run voice |
| Lines | Voice review / per-line regenerate | Text + voice -> new timing |
| Clip prompt | Review banner | Applied to current segment retry |
| Seed | Review banner | Changes clip composition |
| Models | Controls panel, Settings | Next run / next segment depending on stage |
| Hardware | Settings, new-scene modal | Resolution/fps/segment scaling for new runs |

## Minimal-mistake strategy

1. **Lock the style bible** — same positive and negative prompt every segment.
2. **Low motion at joins** — prompts ask for continuous single shots and restrained performance.
3. **Boundary QA** — first frame vs. reference similarity; retry with a new seed when it misses.
4. **Duration QA** — rendered duration vs. planned duration; dark-frame check.
5. **No silent truncation** — if the script runs over 30s, the export reports it; it does not cut dialogue.
6. **Per-segment retry** — a failed clip pauses instead of discarding the run.
7. **Sequential loading** — only one heavy model is called at a time, which matters on 4–8 GB.

## Target length

- Dialogue duration comes from the actual generated WAV, not the estimate.
- A small tail (0.35s) is appended to each line so cuts do not clip the last consonant.
- If dialogue + tails is shorter than the target, the planner inserts **silent hold segments** (3s each) anchored to the previous frame until the target is reached.
- If the result is over 30s, the app warns at voice time and at export. Shorten the script or lower the target; nothing is removed automatically.
