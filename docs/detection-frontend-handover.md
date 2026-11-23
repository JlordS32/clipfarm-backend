# Multi-signal detection: frontend handover

Drafted 23 November 2026 for the frontend agent. Status: the backend fields below are implemented and documented in [the API reference](api.md), which is authoritative if the two differ. The UI changes are proposed. [The detection roadmap](detection-roadmap.md) tracks later signals.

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

Recording page:

1. **Signals line** under the scan summary: which signals the scan used and which were unavailable, with the reason on hover or in a tooltip. Unavailable is not the same as zero; do not render an unavailable signal as an empty or flat bar.
2. **Why chips** on each candidate: one chip per nominating signal ("Loud", "Most replayed", "Chat spike"), with agreeing families emphasized. Chat words appear as a short quoted line.
3. **Order** by `score`, with the audio dB `strength` kept as secondary detail, not the headline.
4. **Older scans** without `signals` render as today.

Quality page (later, once the backend splits figures by signal): pick and approval rates per signal, so the owner can see which signals produce clips they post.

## Out of scope for the frontend

No new controls for weighting signals. Weights and reserved shares are tuned through backend analysis the owner promotes.

## Related

- [Detection roadmap](detection-roadmap.md)
- [API reference](api.md)
- [Frontend and backend handoff](frontend-backend-handoff.md)
