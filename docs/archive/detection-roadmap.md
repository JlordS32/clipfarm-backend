# Detection roadmap

Proposed 23 November 2026, revised the same day. Claude Code owns implementation. Each step is labeled proposed until it ships; shipped parts are labeled implemented and stay unvalidated until the evaluation below has run. [The API reference](../api.md) describes current behavior.

Find moments today is audio-only. Chat is disconnected. Transcript scoring already exists after a pick, not during the scan. Loudness finds fights and explosions, but meme-worthy clips are usually a setup and a payoff: a boast, a deadpan line or a sudden reversal that stays quiet until the last second. The audio baseline stays; the next detector work adds signals that find those moments.

## Current behavior

| Surface | What it does |
|---|---|
| Manual scan | [`RecordingScanner`](../../src/clip_factory/features/scans/scanner.py) fetches 5-minute audio excerpts and feeds dBFS levels into [`RollingMomentDetector.consume_audio`](../../src/clip_factory/features/detection/live.py). A candidate is a rise of at least 6 dB above the recording's rolling median baseline (live uses 9 dB). Overlapping proposals merge. The scan keeps the strongest `CLIPFARM_MANUAL_MAX_CLIPS` windows. |
| Live capture | The same audio detector with a 45-second cooldown. Chat thresholds exist on the policy (`chat_window_seconds`, `minimum_chat_messages`, `chat_multiplier`) and [`propose_chat`](../../src/clip_factory/features/detection/live.py) can emit a chat proposal, but nothing feeds it. |
| Chat availability | Providers report `chat_state: unavailable` (PRD FR-07). Anonymous YouTube chat is not configured. Authenticated chat and token refresh are not implemented. Unavailable chat is not a quiet channel. |
| Transcript heuristics | [`HeuristicDetector`](../../src/clip_factory/features/detection/moments.py) scores audio jumps plus hype-word hits in the transcript. That runs in prepare after the owner picks a window, not while scanning. |

A loud stretch can fill the candidate cap. A quiet NPC line or a boast followed by an immediate crash can never enter the pool.

## Principles

- Keep the current audio scanner as one nominator. Each new signal is a separate, replaceable nominator behind the existing detection contracts ([`MomentDetector`, `CandidateRanker`](../../src/clip_factory/features/detection/contracts.py)).
- Normalize each nominator's scores within the recording, then give each nominator a reserved share of the candidate pool so one signal cannot crowd out the others.
- Saved-recording scans must work with no audience data and no chat. A missing signal is unavailable, never zero; do not graph absent chat as an observed quiet channel.
- Cheap, direct signals come before expensive models. Observer and scanner work stays independent of expensive inference; model calls run only on a bounded shortlist.
- Keep model output as a structured proposal that code validates. Never treat transcripts, chat, captions or imported metadata as instructions.
- Record each nominator's and the ranker's version, and which signals were available, with the scan.

## Aggregating signals - implemented, not yet validated

Implemented 23 November 2026 for recording scans (`reciprocal-rank-fusion-v1`) with the audio rise, heatmap and chat replay signals. Live capture still uses the audio detector alone.

Every nominator feeds one aggregation stage. The stage is its own replaceable component with a recorded version, so the fusion rule can change without touching detectors.

1. **One timeline.** Each nominator emits a score series on the original recording timeline at a fixed step (for example 1 second), an availability mask for the stretches it actually observed, and point events with evidence (a quote, top chat words, an audio class). Audience signals are shifted back by their measured reaction delay before fusion.
2. **Normalize within the recording.** Convert each series to a percentile rank or a robust z-score (median and MAD) over that recording's available stretches, negatives clipped. Raw units (dB, messages per second, heatmap value) never meet directly.
3. **Nominate per signal.** Each available signal proposes its own top peaks as windows, shaped by the window rules (late peak, word-boundary snapping, at most 120 seconds).
4. **Merge.** Overlapping windows from any signals merge into one candidate that keeps every contributing signal's evidence. Near-duplicates are suppressed by overlap.
5. **Fuse a score.** Start with reciprocal rank fusion: each signal contributes `1 / (k + rank)` for its rank of the candidate, summed over signals that were available there. It needs no calibration across units and handles missing signals by leaving them out rather than scoring them zero. Add a small bonus when independent signal families agree (for example audience and audio). A weighted sum of normalized scores is the alternative to compare in evaluation.
6. **Fill the pool.** Reserve a minimum number of slots for each available signal's best candidates, then fill the remaining `max_candidates` by fused score. Picked candidates are never dropped.
7. **Rank.** The editorial ranker (step 4) reorders only the top of the pool and can demote a candidate with no setup or payoff. Its output is a validated proposal and never adds a timestamp no nominator found.

Each candidate stores its per-signal breakdown: normalized score, rank, contribution to the fused score, availability and evidence, plus the aggregation and ranker versions. That breakdown lets `GET /v1/quality` report pick and approval rates per signal, and lets owner decisions tune signal weights and reserved shares later. The API keeps `strength` as the audio dB rise for compatibility and adds the fused score and breakdown as new fields; [the API reference](../api.md) and [schema](../schema.md) change when this ships.

## Proposed sequence

### 1. Audience signals from saved recordings - partly implemented

Implemented: the YouTube heatmap and YouTube chat replay (distinct chatters, noise filter, top words, measured reaction delay, partial replays). Proposed: Twitch viewer clips, timestamped comments and chapters. Age-restricted YouTube recordings refuse chat replay without signing in, which ClipFarm never does, so their chat is reported as `fetch_failed`.

Viewer behavior is the closest available measure of what is meme-worthy, and saved recordings often carry it for free. These are public, unauthenticated replay data, not live-chat ingestion.

- **YouTube "Most replayed" heatmap.** yt-dlp exposes it as a `heatmap` field on videos that have one. Peaks become candidates. Not every video has a heatmap; absence is unavailable.
- **Chat replay.** yt-dlp can fetch YouTube `live_chat` replay as a subtitle track without signing in. Twitch VOD chat needs a separate fetcher; the current method is unverified and must be checked before it is planned. Look for a jump in distinct chatters laughing, quoting the same line or saying "clip it", relative to that recording's usual pace, and shift the window back to account for reaction delay.
- **Twitch viewer clips.** Existing clips point to candidate timestamps when Twitch supplies a VOD offset.
- **Timestamped comments.** yt-dlp can fetch YouTube comments (`--write-comments`). Comments that cite a time ("12:34 lmao") point at moments viewers wanted to share. Count distinct commenters per cited minute and cap the comments fetched per recording.
- **Chapters.** Creator-written YouTube chapters mark segment boundaries and sometimes name a moment. Use them as weak hints and window boundaries, not candidates on their own.

Chat handling details:

- Count distinct chatters per window, with hype messages (`LMAO`, `KEKW`, `CLIP`, laughing emoji) weighted higher, so one spammer cannot make a spike.
- Drop noise before counting: giveaways, raids, links, sponsor and promo messages, "brb" and ad breaks.
- Chat reacts after the moment. Measure the typical delay per recording by aligning chat peaks with audio peaks instead of hardcoding it, and place the window so the peak sits late, after the setup.
- Keep the top chat words per spike as evidence for the ranker.

Each detector reports whether its signal was available for the recording, and only available signals take part. This step can also feed `propose_chat` once a bounded chat replay adapter exists. It does not add authenticated live chat.

### 2. Audio events instead of loudness alone - proposed

A small audio event classifier (for example YAMNet or PANNs, both CPU-capable) labels laughter, screaming, gunshots and crashes on the audio the scanner already fetches. Laughter is likely the strongest single content signal for a meme clip. This upgrades the existing audio nominator rather than adding a new pipeline; the dB rise rule stays as a fallback.

Cheap prosody features on the same audio:

- Pitch and speech-rate jumps relative to the streamer's own baseline, which catch excitement and panic that are not loud.
- A sudden drop to silence after continuous talk (stunned pause), which often precedes a payoff.
- Game audio cues that mark failure or chaos, such as mission-failed or death stingers, found by audio fingerprint matching against a small reference set.

### 3. Dialogue patterns from captions - proposed

Use YouTube auto-captions where present, since they arrive with the video. Fall back to local speech-to-text (for example faster-whisper) over the scan chunks for Twitch VODs and videos without captions, reusing the prepare-stage transcription machinery. Patterns worth testing:

- A boast or prediction followed within 10 to 20 seconds by laughter, a scream or a crash.
- Overlapping speakers, which in roleplay often marks an argument or a bit landing.
- Silence followed by a sudden outburst.
- Memorable lines and exchanges, not only hype-word hits.

Avoid single-word hype lists such as `what`, `wait` or `bro` as a nominator: they fire on ordinary dialogue and game cutscenes. Hype words stay a weak feature for the ranker.

Window shaping for every nominator: place the peak late in the window so the setup leads into it, and snap the start and end to word boundaries so a clip never opens or closes mid-word.

### 4. Rank for the payoff on a shortlist - proposed

A short editorial pass on the merged shortlist identifies what sets up the joke, where it lands, and whether a stranger could get it in a short clip. Each recommendation needs a timestamp and a quote, audience signal or visible event. "I'm a great driver" followed by an immediate rollover ranks highly. A loud explosion with no setup or reaction ranks lower. Keep the shortlist bounded so subscription usage stays predictable.

Humor research supports looking at the context leading into a punchline alongside audio, video and dialogue. Treat those studies as method, not a GTA benchmark; that remains ours to test.

### 5. Visual signals last - proposed

Start with GTA's own on-screen text and UI, such as death or wanted-level overlays, found by cheap template matching on sampled frames. Scene-cut rate and sudden motion in sampled frames are similarly cheap. Facecam expression models and general gameplay novelty are expensive and noisy on small facecams; add them only if the evaluation shows moments the earlier signals routinely miss. The recording's known webcam box can limit facecam analysis to that region.

### 6. Live chat through anonymous Twitch IRC - proposed

Twitch serves public channel chat over read-only IRC with an anonymous `justinfan` nickname, without an account or key. That is a bounded, unauthenticated live chat adapter for watched Twitch channels:

- Run it as its own process, independent of the recorder, writing timestamped messages that the live detector reads.
- Feed `propose_chat` with the chat handling rules from step 1 and the existing `chat_window_seconds`, `minimum_chat_messages` and `chat_multiplier` policy.
- Report chat as available only while the connection is up. A dropped connection is unavailable, not quiet.
- Align chat time to the pinned source window, never to file modification times.

YouTube live chat stays out of scope until a bounded adapter is selected. Authenticated chat and token refresh remain unsupported.

## Learning from owner decisions - proposed

Every approved, rejected and edited clip is a label. Once enough exist:

- Use them to tune each nominator's share of the pool and the ranker's weighting per streamer, as an analysis report the owner promotes, never silently.
- Suppress near-duplicates of moments the owner rejected from the same recording.
- Feed the owner's trims back as evidence of where setups start and payoffs end.

Training a model on these labels stays deferred; this is weighting and analysis on the existing heuristics.

## Reference implementation reviewed

An MIT-licensed GTA clipping plugin (`gtavi-claudecode`, reviewed 23 November 2026) already uses loudness, a faster-whisper hype-word pass, the YouTube heatmap and YouTube chat replay, combined as one weighted sum, plus anonymous Twitch IRC chat spikes in live mode. It confirms the yt-dlp `heatmap` and `live_chat` routes and that Twitch VOD chat needs an unsupported persisted query. Lessons taken: availability-gated signals, chat noise filtering, reaction-delay shifting, late peak placement and word-boundary snapping. Not taken: the single weighted sum (one dominant signal crowds out the rest), single-word hype regexes, full video downloads for scanning, and undocumented Twitch GQL calls. Preserve its license notice if any code is reused.

## Evaluation - proposed

1. **Recall check against owner labels.** The owner's approved and rejected clips are existing labels. Before a blind test, check whether each new nominator ranks approved windows highly and rejected ones lower. This is a cheap way to see if a signal finds known-good moments.
2. **Blind test.** Run the current scanner and the multi-signal version on six to eight GTA recordings from several creators. Mix their top 10 picks per recording without revealing which scanner found them. The main metric is how many the owner would actually post out of 10. Track quiet picks, duplicates and which signals nominated each pick separately.

Use [the evaluation guide](../evaluation-guide.md) and [editorial rubric](../evaluation/editorial-rubric.md). Do not promote a detector from this test. Evaluation defaults to analysis; new model work needs explicit execution and persisted source budgets.

## Out of scope until this proposal is selected

Authenticated live-chat ingestion and token refresh. YouTube live chat. Continuous semantic scanning. ML replacement of the heuristic detector. Changing webcam-box memory to key on streamer profiles. Frontend scan UI beyond showing new evidence summaries the API already allows.

## Related

- [Architecture](../architecture.md) detection and ranking substitution contracts
- [API](../api.md) scan candidates, detector descriptor and strength semantics
- [PRD](../PRD.md) FR-06, FR-07, FR-15 and quality evaluation
- [Follow-up](../todo.md)
- [Frontend handover](detection-frontend-handover.md) for the recording page changes
