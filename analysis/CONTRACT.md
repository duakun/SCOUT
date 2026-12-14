# SCOUT video analysis: data contract (v2, prompt scout-v4)

Shared contract between the offline analyzer (`analyzer.py`, `analysis/*`) and the page (`index.html`),
linked by the video `id` used in `data/state.json` (e.g. `yt-abc123def45`, `bilibili-BV…`).
The AI only labels videos for the `#rank` filters (the creative reports of v1 were removed):

- **video kind**: `creator` | `gameplay` | `ad` | `other` (rules VK1–VK7 in `analysis/rules.py`);
- **game type**: `Hyper-casual` | `Hybrid-casual` | `Casual` | `Uncertain` (rules R0–R6, AD).

Only Shorts (the page's rule: `is_short`, else duration ≤ 180 s) are analysed. The game type never uses
hook quality, virality, editing, engagement, views or any metric.
All human-readable text is Vietnamese, plain text: paragraphs separated by `\n`, bullet lines start with `- `.
No HTML or Markdown beyond that; the page escapes everything.

## Files

| Path | Size | Loaded |
|---|---|---|
| `data/analysis/index.json` | small (labels only) | once at page start, for filtering |
| `data/analysis/reports.json` | larger (evidence per video) | never by the page; kept for auditing a label |
| `data/analysis/index.sample.json` | **MOCK, hand-written test data** for `?sample=1`; ids match `data/state.sample.json` | same as above when `?sample=1` |

Production files are produced by the GitHub Actions scan and published to Pages (restored from the live site each run, like `state.json`). The repo only holds empty placeholders: `index.json` with every top-level key present and empty values (`counts` all 0, `items` `{}`), and `reports.json` as `{"schema":1,"updated_at":null,"items":{}}`. The page also tolerates the minimal form `{"schema":1,"items":{}}`. A `cross` key left by v1 is ignored.

## `index.json`

```json
{
  "schema": 1,
  "updated_at": "2026-12-14T03:00:00Z",
  "prompt_version": "scout-v4",
  "classifier_version": "2.0",
  "model": "gemini-…",
  "counts": {"completed": 0, "blocked": 0, "failed": 0, "pending": 0},
  "items": {
    "<video id>": {
      "status": "completed | blocked | failed | pending",
      "game_type": "Hyper-casual | Hybrid-casual | Casual | Uncertain | null",
      "confidence": "high | medium | low | null",
      "footage_type": "gameplay | ad_creative | trailer | reaction | livestream | non_game | null",
      "video_kind": "creator | gameplay | ad | other | null",
      "limited_footage": false,
      "duplicate_of": null,
      "reason": null,
      "analyzed_at": "ISO-8601 or null",
      "attempts": 1
    }
  }
}
```

Rules:
- `game_type`, `confidence`, `footage_type` and `video_kind` are non-null **only** when `status` is `completed`.
- `video_kind` is null in labels written before scout-v4; the page then treats `footage_type` `non_game` as `other` and `ad_creative` as `ad`.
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
      "creator_presence": "on_camera | voice_only | none | unclear",
      "game_scope": "mobile_casual | core | no_game | unclear",
      "gameplay_presence": "observed | absent | unclear",
      "game_hint": "tên game nhìn thấy trên màn hình, hoặc null",
      "classification": {
        "game_type": "Hyper-casual",
        "confidence": "medium",
        "alt_class": "Hybrid-casual | null",
        "rationale": "1–3 câu, dựa trên bằng chứng",
        "missing_evidence": ["…"],
        "rule_trace": ["R2: …"],
        "video_kind": "gameplay",
        "kind_rule": "VK6",
        "kind_reason": "Video gameplay"
      },
      "evidence": [
        {"start_s": 4, "end_s": 7, "dimension": "core_mechanic | gameplay_loop | progression | meta_systems | complexity",
         "status": "observed | inferred | unknown | absent_in_this_video", "observation": "…"}
      ],
      "model": "gemini-…",
      "prompt_version": "scout-v4",
      "analyzed_at": "…",
      "source_fingerprint": "…"
    }
  }
}
```

## Page behaviour (index.html)

- Filter group "Loại video (AI)": hash key `vk` with values `fit` (default, omitted from the hash) | `creator` | `gameplay` | `ad` | `all`. `fit` = Shorts whose `video_kind` is not `other` (not analysed yet counts as fit); a single kind = Shorts with that `video_kind`; `all` = every video, long ones included. It replaces the old "Định dạng" group; the old hash key `f` is accepted and ignored.
- Filter group "Loại game (AI)": hash key `gt` with values `all` (default) | `hyper` | `hybrid` | `casual` | `uncertain`, mapping to `Hyper-casual` | `Hybrid-casual` | `Casual` | `Uncertain`.
- The old keyword genre pool (`genres` non-empty, previous default `g=mobile`) still applies silently. The ranking order (views, then newest) is unchanged; the AI filters only remove videos. The old hash key `g` is accepted and ignored.
- Filtering never triggers a network request; the page never loads `reports.json`.
- If `index.json` is missing or invalid, "Loại video" keeps only `fit` (= all Shorts) and `all` enabled, "Loại game" only "Tất cả", and cards show no badge.

## Clarifications (agreed after the first implementation)

- `evidence[].start_s` / `end_s` may be `null` when `status` is `unknown` or `absent_in_this_video`; they are required numbers when `status` is `observed` or `inferred`.
- `Uncertain` always carries `confidence: "low"`.
- A duplicate (`duplicate_of` set) is `completed` with the original's labels and has no evidence record under its own id; if the original is not completed yet, the duplicate stays `pending`.
- `data/analysis/jobs.json` is internal analyzer bookkeeping (cache keys, attempts, raw observation records so a classifier change can re-classify without a model call). The page never reads it, but CI restores and publishes it next to `index.json` and `reports.json`; if lost it is rebuilt from them.
- `data/analysis/last_run.json` is the run summary (counts, cache hits, duplicates, requests, tokens, duration, model, stop reason). Published for transparency; contains no secrets.
