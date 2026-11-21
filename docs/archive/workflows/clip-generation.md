# Clip generation workflow: iShowSpeed sample and proposed service

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


Recorded 20 November 2026. The first workflow describes the saved earlier run in the separate upstream checkout. The second is proposed behavior from the [implementation plan](../implementation-plan.md) and [service plan](../service-plan.md), not an implemented service.

## 1. What actually happened in the sample

The source metadata identified the channel as `IShowSpeed` and the URL as `https://www.youtube.com/watch?v=hwSg39yIBGU`. This is a historical source reference, not a new live-status or content-authenticity verification.

The assistant used the upstream skill-guided script workflow. The skills supplied instructions and CLI entry points; the assistant connected the stages and supplied decisions. There was no independent backend agent running this loop.

```mermaid
flowchart TD
    A["Script: discover streams with streams.py"] --> B["Assistant: select iShowSpeed and a 90-second sample"]
    B --> C["Tools: fetch separate video/audio and combine with FFmpeg"]
    C --> D["Script: moments.py extracts audio and timestamped words"]
    D --> E["Script: score three candidate intervals"]
    E --> F["Assistant: pick candidate 1, sample seconds 0.70-23.78"]
    F --> G["Assistant: title and settings - react layout, auto camera, word captions"]
    G --> H["Script: cut.py detects webcam, cuts, captions and normalizes audio"]
    H --> I["Script: check.py runs technical checks"]
    I --> J["Assistant: preserve source metadata and inspect preview frames"]
    J --> K["23.1-second MP4 and draft post caption; no upload"]
```

The assistant invoked the stages individually and handled their outputs. Reading a skill did not itself schedule the next command or decide a moment. The exact download/capture command is not preserved in the saved walkthrough; its recorded behavior is fetching separate video/audio and combining them. Do not invent an exact command transcript for that step.

### Saved evidence

These paths are relative to the separate `gtavi-claudecode` checkout, not files shipped in ClipFarm:

| Artifact | What it establishes |
|---|---|
| `jobs/first-walkthrough/WALKTHROUGH.md` | Repeat commands, result checks and known limitations |
| `jobs/first-walkthrough/origin.json` | Source title, creator and original URL |
| `jobs/first-walkthrough/sample.mp4` | Approximately 90-second captured input |
| `jobs/sample-b3043722/transcript.json` | Timestamped transcript; candidate metadata records 185 words |
| `jobs/sample-b3043722/candidates.json` | Three intervals; candidate 1 at 0.70-23.78 seconds with heuristic score 4.0 and reason `hype words` |
| `jobs/sample-b3043722/edits/clip_1.ass` | Generated caption/title instructions |
| `jobs/sample-b3043722/edits/clip_1.json` | Selected boundaries, `react` layout, detected camera geometry, title and source credit |
| `jobs/sample-b3043722/edits/clip_1.mp4` | Recorded output: 23.1 seconds, 1080x1920, 30 fps, with audio |

The title was `This job needs a special ride`. Chat and replay heatmaps were absent. Candidate 1's transcript largely contains game dialogue, so its heuristic score is not evidence of a strong streamer reaction or a good commercial highlight. CPU transcription succeeded after a CUDA library failure. The saved walkthrough reports technical checks passed; this documentation task has not rerun the media pipeline.

### Recorded repeat commands

Run these only from the upstream checkout if intentionally reproducing the old demo. They document the earlier workflow and are not ClipFarm commands.

```powershell
python -X utf8 scripts/streams.py --query "gta 6" --limit 3 --out streams.md
python -X utf8 scripts/moments.py jobs/first-walkthrough/sample.mp4 --top 3 --min 15 --max 25
python -X utf8 scripts/cut.py jobs/sample-b3043722 --pick 1 --layout react --cam auto --title "This job needs a special ride" --title-style box --captions word
python -X utf8 scripts/check.py jobs/sample-b3043722/edits/clip_1.mp4 --caption "This job needs a special ride. Gameplay from @IShowSpeed. Source: https://www.youtube.com/watch?v=hwSg39yIBGU #GTA6 #GTAVI #gaming"
```

The `moment-finder` skill described running `moments.py` and then having the assistant assess candidates. The `clip-cutter` skill described supplying a hook/layout, checking the result and showing it for human review. Its generic example differs from the saved run: the recorded run used `--layout react --cam auto --title`, not the skill's older `facecam`/`--hook` example. The saved artifacts are the authority for what was generated.

## 2. How each intervention is replaced

| Earlier step | Who did it | Proposed replacement | Plan package |
|---|---|---|---|
| Choose a stream | Assistant after scripted discovery | Owner-configured watchlist, persistent source observer and coordinator reconciliation | P5 |
| Capture a short sample | Assistant orchestrated capture tools | Separate recorder, timed segment manifest and durable materializer | P5 |
| Transcribe and score | Scripts | Packaged resident transcription and signal proposal functions | P1-P2, P5 |
| Decide the worthwhile moment/bounds | Assistant chose candidate 1 | Bounded editorial worker using transcript, frames and available signals | P0-P2 |
| Write title and post text | Assistant | Grounded structured editorial proposal with source credit | P2 |
| Supply layout/edit settings | Assistant, with scripted webcam detection | Scripted crop proposals, model layout judgment and deterministic validation | P2 |
| Launch stages and handle errors | Assistant invoked commands | Durable jobs, fenced worker claims, retries and visible waits | P3 |
| Preserve provenance | Assistant connected metadata | Required source/import/revision contracts | P1-P3 |
| Inspect preview frames | Assistant visual reasoning | Bounded model preview assessment plus technical checks | P2 |
| Decide the clip is approved | Not established by producing a demo | Owner approves an exact revision through shared API/Discord commands | P4, P6 |
| Upload to social platforms | Not done | Separate future publisher for approved revisions | Deferred |

The model replaces editorial judgment. Code replaces orchestration. Owner review remains a product decision, and authentication renewal can still require the owner.

## 3. Proposed unattended workflow

```mermaid
flowchart TD
    A["Owner: configure a permitted Twitch channel and policies"] --> O["Observer: persist live/category changes and eligible capture intent"]
    O --> N["Coordinator: reconcile sessions, recorder capacity and leases"]
    N --> B["Recorder: rolling segments and independent chat ingestion"]
    B --> C["Code: propose and merge moments from available signals"]
    C --> D["Code: pin segments, wait for post-roll, save immutable source"]
    D --> E["Code: transcript, sampled frames and versioned evidence packet"]
    E --> F["Editorial worker: keep, reject or needs_review; propose bounds and text"]
    F --> G{"Code: validate proposal and disposition"}
    G -->|"valid keep"| H["Code: FFmpeg edit and technical checks"]
    G -->|"reject"| R["Record rejection and release eligible storage"]
    G -->|"uncertain or invalid after bounded correction"| U["Owner review with evidence and reason"]
    H --> Q["Editorial worker: sampled preview assessment"]
    Q -->|"accept"| V["Register exact revision in owner review queue"]
    Q -->|"revise once if budget remains"| H
    Q -->|"reject or unresolved"| U
    V --> W["Owner: approve, reject or request changes"]
    W -. "approved revision; later work" .-> X["Per-platform publishing and reconciliation"]
    F -. "quota or login unavailable" .-> Z["Code: visible wait state, bounded backlog and owner alert"]
    Z -. "admission available" .-> F
```

The editorial call budget includes selection, corrections and preview assessments: at most three invocations per candidate, and at most one automatic rerender. The diagram's revision and wait edges do not imply an unlimited loop. Quota/auth waiting releases a worker slot and consumes no continuous reasoning. Safe retry, cleanup and resumption are backend responsibilities.

The observer watches source availability, not gameplay semantics. The database stores operational state and artifact references. Video arrives continuously into a bounded rolling buffer; selected windows are materialized for processing and old unpinned footage expires. Detection/ranking, editorial and media modules have separate contracts so later ML replacements can reuse this flow.

Every long-running stage persists its inputs and outcome through durable jobs once P3 is complete. Discord reports that state rather than guessing from agent conversation history. Capture can continue during editorial waits only within the configured storage and candidate budgets.

The first implementation increment uses saved footage to prove the middle of this flow. P5 adds live Twitch capture. P7 tests local unattended recovery before initial production on the current Windows machine. Cloud migration is optional later work and validates each moved component on its new runtime. Publishing remains deferred, and the sample has not been uploaded or approved for a campaign.
