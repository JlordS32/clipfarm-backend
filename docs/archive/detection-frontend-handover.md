# Multi-signal detection: frontend handover

Drafted 23 November 2026 for the frontend agent. Status: the backend fields below are implemented and documented in [the API reference](../api.md), which is authoritative if the two differ. The recording page changes are implemented (frontend commits 8b5df80 and bc3cdc5): per-signal level meters on each moment, a Why this moment panel, Signals across the stream lanes from `signal_lanes`, Rescan, and the ranking stage. The list below records the original brief. [The detection roadmap](../detection-roadmap.md) tracks later signals.

## What changes for the owner

Find moments stops being audio-only. Each recording scan combines whichever signals are available (audio rise, the YouTube "Most replayed" graph, chat replay, and later audio events, dialogue and visual cues) into one ranked candidate list. The recording page should show why each candidate was proposed and which signals the scan could use.

## API fields

Existing fields keep their meaning. `strength` stays the peak audio rise in dB.

### Scan

`signals`: one entry per signal the scanner tried.

| Field | Meaning |
|---|---|
| `name` | Stable id, for example `audio_rise`, `heatmap`, `chat` |
| `family` | `audio`, `audience`, `dialogue` or `visual` |
| `producer` | Detector version |
| `state` | `available` or `unavailable` |
| `reason` | Why a signal is unavailable: `no_heatmap`, `no_chat_replay`, `fetch_failed` or `unsupported_provider`; null when available |
| `reaction_delay_ms` | Chat only: how far chat trails the moment, already corrected for in the windows |
| `observed_until_ms` | Chat only, after a partial replay: chat after this time was not observed |

`detector.id` is `reciprocal-rank-fusion-v1` for new scans, with the audio detector under `detector.audio`. Older scans keep their audio descriptor. `signals` is null while scanning and on scans finished before fusion.

### Candidate

| Field | Meaning |
|---|---|
| `score` | Fused score: rank agreement across this recording's signals. Relative within the recording, not a probability. Null on older scans |
| `signals` | Per-signal breakdown: `name`, `family`, `percentile` (0 to 1 within this recording), `rank`, `contribution` to `score`, `nominated` (this signal proposed the window), `peak_ms` |
| `evidence.agreeing_families` | Families strong inside the window, for example `["audio", "audience"]` |
| `evidence.summary` | Plain-language reason, now covering every nominating signal |
| `evidence.chat_words` | Up to three most repeated chat words in the window, when chat was available. Viewer text: render as text, never as HTML or links |
| `evidence.nominated_by` | Signal names that proposed the window |
| `evidence.kind` | `audio` while scanning, `fused` after the scan finishes |

Candidates are still listed by `start_ms`; sort by `score` (nulls last) for the ranking. While a scan runs, the list holds audio-only candidates. When it finishes, unpicked candidates are replaced by the fused pool, so their `id`s change: refetch the scan on its `scan_updated` change event instead of holding candidate ids across the finish. Picked candidates stay with their window and id.

## Proposed UI changes

Frontend files as of 23 November 2026: `src/features/recordings/recording-page.tsx` (header stats, moment list), `player.tsx` (caption under the player), `moment-timeline.tsx` (strip under the player), `presentation.ts` (`strengthLabel`) and `api.ts` (zod schemas).

1. **Schemas (`api.ts`).** Add the scan `signals` array and the candidate `score`, `signals`, `evidence.kind`, `evidence.nominated_by`, `evidence.agreeing_families` and `evidence.chat_words`, all optional or nullable so older scans still parse.
2. **Signals line (header).** Under the "Moments found / Picked / Clips ready" stats, show one short line such as "Signals: Audio, Most replayed, Chat (delay 7 s)". Mark unavailable signals muted with their reason in a tooltip ("No chat replay", "Chat could not be downloaded", "Not available for Twitch"). After a partial chat replay, add "chat until 03:12:40". Hide the line while `signals` is null.
3. **Moment rows (list).** Replace the single `+17.1 dB` badge with one chip per entry in `evidence.nominated_by`, labeled Loud, Most replayed or Chat spike. Emphasize the row when `evidence.agreeing_families` has two or more families. Keep `evidence.summary` as the second line and add `evidence.chat_words` as a short quoted line. The dB value moves to the tooltip or detail, not the headline.
4. **Order (list).** Default to best first: `score` descending with nulls last, then `start_ms`. Offer a "By time" toggle. While the scan is still running, `score` is null, so the list stays in time order until it finishes.
5. **Player caption (`player.tsx`).** Same chips and chat words as the row, beside the time range, instead of `strengthLabel`.
6. **Timeline (`moment-timeline.tsx`).** Shade markers by `score` instead of `strength` when scores exist, falling back to `strength` for older scans. Optional: a faint heatmap band behind the track is out of scope until the API exposes the series.
7. **Selection across the finish.** When the scan finishes, unpicked candidates are replaced and their ids change. On the `scan_updated` event that reports the finished state, clear ticked-but-not-submitted selections (or remap them by overlapping window) and refetch, so "Create clips" never sends a stale id. The pick endpoint answers a stale id with `status: "unknown"`; surface that as "This moment was re-ranked, pick it again".
8. **Older scans.** Without `signals` or `score`, render exactly as today.

Viewer text (`chat_words`) is untrusted: render it as plain text, never as HTML or links.

## Out of scope for the frontend

No new controls for weighting signals. Weights and reserved shares are tuned through backend analysis the owner promotes.

## Related

- [Detection roadmap](../detection-roadmap.md)
- [API reference](../api.md)
- [Frontend and backend handoff](../frontend-backend-handoff.md)
