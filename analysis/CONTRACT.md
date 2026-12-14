# SCOUT video analysis: data contract (v1)

Shared contract between the offline analyzer (`analyzer.py`, `analysis/*`) and the page (`index.html`).
Two lanes, linked by the video `id` used in `data/state.json` (e.g. `yt-abc123def45`, `bilibili-BV…`):

- **Lane B (product):** gameplay-evidence game type, used by the `#rank` filter.
- **Lane A (research):** Social Video Analysis v3.0 creative report (Template 02 per video, Template 03 + 01 across videos).

Lane B never uses hook quality, virality, editing, engagement, views or any metric to decide a class.
All human-readable text is Vietnamese, plain text: paragraphs separated by `\n`, bullet lines start with `- `.
No HTML or Markdown beyond that; the page escapes everything.

## Files

| Path | Size | Loaded |
|---|---|---|
| `data/analysis/index.json` | small (labels only) | once at page start, for filtering |
| `data/analysis/reports.json` | large (all reports) | lazily, the first time a report is opened |
| `data/analysis/index.sample.json`, `reports.sample.json` | **MOCK, hand-written test data** for `?sample=1`; ids match `data/state.sample.json` | same as above when `?sample=1` |

Production files are produced by the GitHub Actions scan and published to Pages (restored from the live site each run, like `state.json`). The repo only holds empty placeholders: `index.json` with every top-level key present and empty values (`counts` all 0, `items` `{}`, `cross` `{"available":false,"video_ids":[],"generated_at":null}`), and `reports.json` as `{"schema":1,"updated_at":null,"items":{},"cross":null}`. The page also tolerates the minimal form `{"schema":1,"items":{},"cross":null}`.

## `index.json`

```json
{
  "schema": 1,
  "updated_at": "2026-12-14T03:00:00Z",
  "prompt_version": "scout-v1",
  "classifier_version": "1.0",
  "model": "gemini-…",
  "counts": {"completed": 0, "blocked": 0, "failed": 0, "pending": 0},
  "items": {
    "<video id>": {
      "status": "completed | blocked | failed | pending",
      "game_type": "Hyper-casual | Hybrid-casual | Casual | Uncertain | null",
      "confidence": "high | medium | low | null",
      "footage_type": "gameplay | ad_creative | trailer | reaction | livestream | non_game | null",
      "limited_footage": false,
      "duplicate_of": null,
      "reason": null,
      "analyzed_at": "ISO-8601 or null",
      "attempts": 1
    }
  },
  "cross": {"available": false, "video_ids": [], "generated_at": null}
}
```

Rules:
- `game_type`, `confidence` and `footage_type` are non-null **only** when `status` is `completed`.
- `Uncertain` means analysed but inconclusive. A video that was never analysed is simply absent from `items` (or `pending`); it is NOT `Uncertain`.
- `blocked`: media not reachable (private, removed, CHZZK clip, download refused…). `failed`: model/validation error after retries. `reason` is a short Vietnamese explanation for these two.
- `duplicate_of`: when set, this video reused the analysis of that id (same content re-uploaded); its labels are copied and `reports.json` holds the report under the original id only.
- `limited_footage`: true when only part of the video was viewed (long videos: windows) or the usable footage is under ~15 s.

## `reports.json`

```json
{
  "schema": 1,
  "updated_at": "…",
  "items": {
    "<video id>": {
      "video_id": "<video id>",
      "url": "https://…",
      "platform": "youtube",
      "title": "…",
      "duration_seconds": 45,
      "analyzed_windows": [{"start_s": 0, "end_s": 45}],
      "footage_type": "gameplay",
      "gameplay_presence": "observed | absent | unclear",
      "game_hint": "tên game nhìn thấy trên màn hình, hoặc null",
      "classification": {
        "game_type": "Hyper-casual",
        "confidence": "medium",
        "alt_class": "Hybrid-casual | null",
        "rationale": "1–3 câu, dựa trên bằng chứng",
        "missing_evidence": ["…"],
        "rule_trace": ["R2: …"]
      },
      "evidence": [
        {"start_s": 4, "end_s": 7, "dimension": "core_mechanic | gameplay_loop | progression | meta_systems | complexity",
         "status": "observed | inferred | unknown | absent_in_this_video", "observation": "…"}
      ],
      "timeline": [
        {"start_s": 0, "end_s": 3, "seen_heard": "…", "technique": "…", "viewer_effect_hypothesis": "…"}
      ],
      "lane_a": {
        "hook": {"present": true, "timestamp_s": 0, "text": "…"},
        "keeps_watching": "…",
        "improvements": "…",
        "takeaway": "…",
        "metrics": "Not provided"
      },
      "model": "gemini-…",
      "prompt_version": "scout-v1",
      "analyzed_at": "…",
      "source_fingerprint": "…"
    }
  },
  "cross": null
}
```

`cross` (only when at least two `completed` videos exist):

```json
{
  "video_ids": ["…", "…"],
  "generated_at": "…",
  "model": "gemini-…",
  "context_01": [{"title": "1. Content Overview", "body": "…"}],
  "template_03": [{"title": "1. Hook", "body": "…"}]
}
```

`context_01` keeps the 12 Template 01 section titles in order; `template_03` keeps the 5 Template 03 section titles in order
(Hook; What Works Well; Why Does It Work; Points Needing Improvement; Final Pattern Summary). Missing evidence is written as `Unknown`, absent elements as `Absent`, metrics as `Not provided`.

## Page behaviour (index.html)

- Filter group "Loại game (AI)": hash key `gt` with values `all` (default) | `hyper` | `hybrid` | `casual` | `uncertain`, mapping to `Hyper-casual` | `Hybrid-casual` | `Casual` | `Uncertain`.
- The old keyword genre pool (`genres` non-empty, previous default `g=mobile`) still applies silently so the ranked set and order stay identical to before. The old hash key `g` is accepted and ignored.
- Filtering never triggers a network request; `reports.json` is fetched at most once per page load.
- If `index.json` is missing or invalid, the page works exactly as before, the AI filter shows only "Tất cả" enabled, and cards show no badge.

## Clarifications (agreed after the first implementation)

- `evidence[].start_s` / `end_s` may be `null` when `status` is `unknown` or `absent_in_this_video`; they are required numbers when `status` is `observed` or `inferred`.
- `Uncertain` always carries `confidence: "low"`.
- A duplicate (`duplicate_of` set) is `completed` with the original's labels and has no report under its own id; if the original is not completed yet, the duplicate stays `pending`.
- `data/analysis/jobs.json` is internal analyzer bookkeeping (cache keys, attempts, raw observation records so a classifier change can re-classify without a model call). The page never reads it, but CI restores and publishes it next to `index.json` and `reports.json`; if lost it is rebuilt from them.
- `data/analysis/last_run.json` is the run summary (counts, cache hits, duplicates, requests, tokens, duration, model, stop reason). Published for transparency; contains no secrets.
