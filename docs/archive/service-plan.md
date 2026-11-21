# Clip Factory service plan

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../README.md) for current instructions.


Owner sequence update, 21 November 2026: P5 local backend is implemented; frontend development belongs to a separate agent next. P6 Discord and P7 operational pilots are deferred. See [P5 setup](../live-service.md) and the [frontend handoff](../frontend-backend-handoff.md). Earlier milestone descriptions remain the full future design.
Revision 5 - 21 November 2026. Status: service architecture draft under review.

The [implementation plan](implementation-plan.md) now defines a local-first sequence and acceptance checks. All configuration values and milestone gates remain proposals for review. P0/P1 development is now authorized and has started; deployment remains deferred. See [P0 evidence](p0-feasibility.md) and [local development](local-development.md) for actual progress.

This is the current service-plan draft for ClipFarm. The product targets GTA VI. It brings forward the earlier design and incorporates the [video comparison](research/service-plan-video-review.md). See the [upstream and planning reference](../references/upstream.md) for context.

The [implementation review](reviews/implementation-plan-review.md) makes the observer lifecycle and replaceable algorithm/media contracts explicit. The current heuristics remain the accepted initial detector; future ML training and additional continuous semantic scanning are deferred.

## 1. Selected approach

The user selected option 2: a subscription-authenticated agent worker. Use Codex signed in with the owner's ChatGPT subscription as the initial implementation. This provider choice is a working assumption based on the ChatGPT-first discussion; the `EditorialAgent` boundary permits a later Claude Code implementation without changing capture or job semantics.

Run the backend continuously on the owner's current Windows machine for initial production, after local validation. Cloud hosting is optional later work, with components moved gradually. The backend owns recording, timing, job state, retries, storage, rendering and operational control. A bounded Codex worker makes editorial decisions for queued candidates. It does not own the service scheduler or supervise the recorder.

Start with one stream. Public YouTube is the selected development source; Twitch is an additional provider after owner setup. Channel limits and node capacity are configurable. Support growth through additional recorder nodes and processing workers, without a fixed three-stream ceiling. One account's model allowance remains an independent capacity constraint.

The first production deliverable is playable clips in an owner review queue. Basic Discord status and controls follow the working pipeline. The local frontend, automatic social publishing, multilingual output, commercial campaign submission and a conversational operations agent are later phases.

The selected path uses normal subscription sign-in through Codex. Direct model API billing, Submagic processing and OpenClaw are not initial dependencies. A subscription covers eligible model usage within its limits; hosting, disk, bandwidth and video processing still need a budget. No infrastructure or subscription purchase is part of this planning revision.

## 2. Service architecture

Use one Python codebase organized by feature, with separate supervised processes. Initial production keeps the full setup local, including PostgreSQL and persistent storage. A later cloud migration can move components individually; Linux and Docker Compose remain options to evaluate then. The implementation draft first proves saved-recording processing locally, then adds durable workers and live capture without requiring Docker.

```mermaid
flowchart LR
    Client[CLI / Discord / future frontend] --> API[Service API]
    API <--> DB[(PostgreSQL state and jobs)]
    Observer[Source observer and watch policies] <--> DB
    Coordinator[Coordinator and recovery] <--> DB
    Coordinator --> Capture[Recorder and chat listener]
    Capture --> Segments[Local rolling segments]
    Capture --> Detect[Chat and audio detectors]
    Detect --> DB
    Segments --> Materialize[Recorder-local materializer]
    DB --> Materialize
    Materialize --> Assets[Immutable candidate sources]
    Assets --> Prep[Transcription and frame preparation]
    DB --> Prep
    Prep --> DB
    DB --> Agent[Subscription-authenticated Codex worker]
    Agent --> Decision[Validated edit decision]
    Decision --> Render[Scripted render and technical validation]
    Render --> QA[Bounded editorial preview check]
    QA --> Review[Owner review queue]
    Review --> DB
    Render --> Assets
    API --> Assets
```

Recording resources are reserved. Rendering and agent execution have independent concurrency controls. API handlers persist commands and return job IDs; they do not execute long-running work in the request process.

| Component | Ownership | Initial capacity |
|---|---|---|
| API | Configuration, status, job control, artifact access and review | One process |
| Source observer | Provider checks, observation freshness and persisted capture intent for configured channels | One active owner with a database lease |
| Coordinator | Intent reconciliation, assignments, leases, quota circuit state and recovery | One active owner with a database lease |
| Recorder | Video/audio capture, chat ingestion and segment manifest | One configured stream |
| Materializer | Extract durable candidate sources from node-local segments | Small recorder-local runner |
| Media worker | Whisper transcription, sampled frames, render and technical checks | One processing slot |
| Editorial worker | Start Codex jobs, validate decisions, classify failures | One active invocation per configured account initially |
| PostgreSQL | Authoritative state and durable queue | One persistent database |
| Asset store | Candidate sources, transcripts, frames, revisions and final videos | Persistent filesystem; object storage for remote workers |
| Discord adapter | Owner status, previews and explicit operational commands | Introduced after the API pipeline works |

## 3. How a clip moves through the factory

1. Owner registers a canonical provider/channel and capture policy. Preserve creator credit and any campaign or permission reference.
2. Source observer checks online state/category and persists fresh observations plus eligible capture intent. Coordinator reconciles intent against existing sessions and assigns a recorder lease on a node with capacity. Unknown/stale provider state is visible and follows configured grace policies; duplicate checks or restarts do not create duplicate broadcast sessions.
3. Recorder resolves playback sources, captures video and audio, and ingests chat independently. Keep actual media timestamps and UTC anchors across reconnects.
4. Cheap detectors identify chat bursts and audio changes. Persist signal evidence and candidate intervals, merge overlapping detections, and pin their source segments.
5. Wait for post-roll and closed segments. The recorder-local materializer extracts and validates an immutable source window. Release segment pins only after durable registration.
6. Media worker transcribes the source with a resident Whisper model and samples timestamped frames. Assemble a bounded evidence packet with transcript, source interval, signal evidence, crop proposals, policy and attribution.
7. Editorial worker invokes Codex using subscription authentication. Codex decides `keep`, `reject` or `needs_review`, proposes boundaries, writes a grounded title/caption, and selects an allowed layout or flags a crop concern.
8. Backend validates the response against schema, source bounds, duration rules and allowed values. A valid rejection ends that candidate without rendering. An uncertain candidate remains available for owner review.
9. Media worker executes an approved edit plan through FFmpeg, using the existing caption and crop logic. Technical validation includes dimensions, duration, audio, decoding and timestamp consistency.
10. A bounded Codex preview assessment checks sampled output frames and the edit/transcript evidence for framing, readable text and completeness. It may accept, reject, or request one allowed edit revision. The backend owns any rerender.
11. Register the final revision and provenance atomically. A preview assessment does not prove the full audiovisual output is correct. Expose technical results and editorial uncertainty separately in the review queue.
12. Owner approves, rejects or requests another edit. Approval belongs to an exact revision; changing the edit invalidates that approval. Publishing is a later consumer.

Offline imports use the same pipeline so we can evaluate repeatably. The earlier 90-second sample proves basic file processing, not editorial performance or unattended reliability. Build a representative labeled set before tuning detection and agent instructions.

The observer starts from configured channels and resumes monitoring after restart without requiring a new video URL. It runs independently of the recorder and editorial worker. Later broader discovery can feed the same watch-policy/intent contracts. Source observation does not analyze gameplay; capture/detection do that separately. See implementation-plan section 3.2 for lifecycle details.

## 4. Editorial agent contract

The initial Codex worker receives prepared evidence and returns a decision. It is not given production database credentials, social account credentials or responsibility for executing arbitrary edits. Begin with prepared inputs and no discretionary external tools; add narrowly scoped evidence requests only if evaluation demonstrates a benefit.

| Input | Required information |
|---|---|
| Identity | Job/attempt, candidate, source digest, original broadcast and source offsets |
| Transcript | Word timestamps and surrounding context; no unsupported speaker labels |
| Visual evidence | Timestamped frames showing gameplay, webcam and scene changes |
| Signals | Chat/audio evidence with timing and uncertainty |
| Policy | Allowed layouts, duration range, caption/title style, language and campaign rules version |
| Provenance | Original URL, creator identity and required credit text |

The result schema includes:

- Decision: `keep`, `reject` or `needs_review`, with a concise explanation.
- Selected start/end offsets inside the supplied source window.
- Evidence timestamps supporting the selected moment and title.
- Title and caption, with uncertain statements identified rather than invented.
- Allowed layout, crop recommendation and concerns; the backend validates crop geometry.
- Editorial reason codes, such as missing payoff, ordinary dialogue, loading screen, unclear reaction or poor visual evidence.
- For preview assessment: accept/reject/revise plus a bounded replacement edit plan when permitted.

The model must distinguish observed streamer behavior from scripted game dialogue where evidence permits. It can mark that distinction uncertain. It must not invent dialogue, reactions, game facts or scores. A numerical confidence is optional evidence, not a calibrated probability of quality or virality.

Heuristic scores nominate and prioritize candidates; they do not establish editorial approval. The agent must assess the supplied transcript, sampled frames and context, cite the event/setup/payoff that supports a keeper, and explain its decision beyond repeating a metric. High activity can still be ordinary dialogue or noise; a quieter event may be worthwhile if it reaches the packet. The agent sees bounded prepared evidence, not a continuous full-stream viewing. Missing audiovisual context or an unsupported interpretation becomes a stated concern or `needs_review`, not invented understanding.

Transcripts, chat, on-screen text and imported metadata are untrusted content, never instructions to the worker. The runtime sees only its candidate packet and an explicit editorial instruction set, not the source checkout, unrelated jobs or owner chat history.

Use fresh bounded context per candidate. A retry starts from the stored packet and instruction version. Do not accumulate an indefinite conversation across streams. Store the compact decision, execution metadata and redacted diagnostics rather than relying on CLI conversation history.

Schema conformity does not establish factual correctness. Code enforces source bounds, positive duration, allowed settings, maximum text lengths and evidence references. Invalid results cannot generate render commands. Capture rejected/uncertain examples for the quality evaluation set.

## 5. Subscription-authenticated Codex execution

Initial adapter: a Python process wrapper around the unmodified Codex CLI in a dedicated runtime. Use `codex exec` non-interactively, with a version-pinned CLI and selected account-available model. The local installation inspected during planning is Codex CLI `0.154.0`; production must pass its own compatibility test rather than assume the local version's behavior.

The CLI supports JSONL execution events, a final response constrained by `--output-schema`, image attachments and an output file for the final message. These are integration capabilities, not proof that a hosted run works with the intended account. [Non-interactive execution](https://learn.chatgpt.com/docs/non-interactive-mode).

Runtime requirements:

- Dedicated service account and private persistent Codex authentication/configuration volume. Complete normal ChatGPT sign-in on that runtime; device-code login is available where the account/settings permit it. Initial login and later reauthentication can require the owner.
- Preserve refreshed credentials across container restarts. Keep one credential-owning runtime per account initially; do not place a shared writable auth cache on a network filesystem for multiple workers.
- Require confirmed ChatGPT authentication at admission. Exclude API-key environment variables and unintended API-provider configuration. Unexpected authentication mode blocks editorial admission.
- Verify purchased-credit fallback is off in the account where available if the owner wants included-allowance-only operation. The worker must not enable paid usage, switch accounts, or automatically buy resets/credits.
- Pin the model selection and effort in configuration. A missing model becomes a visible configuration error; do not silently select another model or billing path.
- Start each run in an application-owned isolated job directory. Use read-only evidence mounts, a read-only filesystem sandbox for model tools, and externally enforced process/network permissions. A filesystem sandbox alone does not enforce every tool or network boundary.
- Disable unnecessary hooks, plugins, inherited personal configuration and discretionary command tools through supported runtime policies. Verify this with a negative test. If the chosen CLI cannot enforce the required initial permissions, stop the deployment gate and revise the adapter configuration.
- Persist JSONL execution metadata and the final decision through the parent worker. Parse events separately from the final response; validate job/attempt ownership before committing results.
- Apply process deadlines and kill the entire subprocess group on timeout or cancellation. An interactive approval request returns a visible blocked state instead of waiting forever.

OpenAI documents saved subscription authentication for non-interactive runs and headless login, while recommending API keys as the general automation default. Our selected subscription route therefore needs an explicit hosted compatibility gate. Use a private service workspace and normal owner sign-in; do not expose the authenticated runtime to public CI or untrusted repository execution. [Authentication](https://learn.chatgpt.com/docs/auth?surface=cli), [automation authentication](https://learn.chatgpt.com/docs/non-interactive-mode#authenticate-in-automation).

This option consumes signed-in Codex allowance. It does not depend on the separate Pro API-credit benefit. Subscription entitlements and usage sharing can change, so check the deployed account's current allowance and terms before rollout. [Current usage guidance](https://help.openai.com/en/articles/20001625-understanding-chatgpt-and-codex-usage-limits).

## 6. Limits, failures and bounded autonomy

Proposed starting configuration values are named policy settings, subject to benchmark results:

| Setting | Starting value |
|---|---|
| `online_poll_seconds` | 60, subject to provider rate limits |
| `segment_target_seconds` | 15; actual boundaries follow source keyframes |
| `rolling_buffer_minutes` | 10 for unpinned segments |
| `candidate_preroll_seconds` / `candidate_postroll_seconds` | 20 / 25 |
| `chat_window_seconds` / `chat_baseline_seconds` | 10 / up to 300 |
| `candidate_cooldown_seconds` | 45, with overlap merging |
| `final_clip_seconds` | Usually 15-30; default maximum 60; longer profiles configurable |
| `media_slots_per_node` | One initially |
| `editorial_slots_per_account` | One initially |
| `editorial_timeout_seconds` | 180 per invocation initially |
| `max_editorial_invocations_per_candidate` | Three: selection, preview assessment, assessment after an optional revision |
| `max_automatic_rerenders` | One; further correction goes to owner review |
| `packet_frame_limit` | Twelve sampled frames initially, with a bounded transcript/context size |

The preview assessment can return a replacement edit plan in the same response. A second preview assessment after the rerender can accept or reject; it cannot start an unlimited repair loop. Timeouts, quality rejections, schema errors, quota limits and authentication failures are different outcomes.

| Failure or condition | Backend behavior |
|---|---|
| Model quota exhausted | Set account to `quota_paused`, move affected jobs to `waiting_quota`, and schedule admission after a reported reset or a bounded recheck |
| Expired/revoked login that refresh cannot recover | Set `auth_required`, alert owner with reauthentication instructions, and wait |
| Temporary network/model service failure | Bounded retry with jitter and a shared backoff/circuit state |
| Invalid decision/schema | At most one bounded correction within the total invocation budget, then `needs_review` |
| Missing evidence or failed crop | Reject or send to review according to policy; do not invent an edit |
| Interactive permission needed | Mark blocked and expose the reason; no indefinite terminal wait |
| Model/CLI unavailable after update | Pause that adapter, keep diagnostics, roll back through the tested deployment path |
| Backlog/storage budget exceeded | Pause new candidate admission or capture according to explicit priorities; emit an operational event |

Quota waiting does not consume ordinary processing retries. Read a reset time from a documented response when available; otherwise use conservative rechecks rather than inventing an exact remaining allowance. Do not make model calls solely to poll health or keep the agent alive. Local process/auth diagnostics and service events provide ordinary health signals.

Recording can continue during editorial pauses only while its buffer and durable candidate budgets permit. Materialize selected sources before they age out of the buffer. Enforce pending-candidate count/byte/age limits; explicit expiration changes state and alerts rather than silently deleting work. A quota pause can delay review for hours or longer, so it is excluded from ordinary processing-latency targets and reported separately.

CLI token usage is a measurement, not a guaranteed remaining-plan balance or a dollar spend meter. Control admission through call counts, context size, timeouts, model/effort, account state and configured concurrency. Actual sustainable clips per day must be measured, including usage from the owner's other Codex/ChatGPT work.

## 7. Persistent state and queue correctness

Use PostgreSQL for service state and the initial durable queue. Claims use short `FOR UPDATE SKIP LOCKED` transactions; media/model work happens after committing the claim. Keep feature models, constraints and migrations together, using indexed relationships and partial indexes for runnable work. [PostgreSQL queue-related locking](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE).

Core records: streamer/watch policy, source observation, capture intent/session/epoch, segment, candidate, job/attempt, editorial decision, clip revision, artifact, review, event, worker/node lease and agent-account state. The database stores metadata and artifact references, not video payloads. It stores opaque credential references and operational account state, never account tokens.

An editorial attempt records candidate/source digests, packet artifact, prompt/schema versions, CLI/model/effort, timing, sanitized outcome, decision artifact and observed usage. Decision application checks both the source revision and lease token. Credentials and temporary signed playback URLs are redacted from logs and events.

Job states include `queued`, `running`, `retry_wait`, `waiting_quota`, `auth_required`, `blocked`, `succeeded`, `failed`, `cancelled` and `expired`. A semantically uncertain result is a successful evaluation with a `needs_review` disposition, not a crash to retry indefinitely. Clip approval is separate and revision-specific.

Queue invariants:

- At-least-once execution with idempotent visible results, not a promise of exactly-once subprocess execution.
- Atomic claim, renewable lease and fencing token. An expired attempt cannot overwrite a newer result.
- Unique stage submission key from input digest, stage version and policy revision. Merge overlapping detections within their original broadcast.
- Complete a stage and insert its successor in one transaction. Late process output is ignored after cancellation or ownership loss.
- Write attempt-scoped artifacts, validate them, then publish a single winning revision atomically. Reconcile orphan files after crashes.
- If a model run may have completed before a timeout, prefer a valid matching saved result; do not launch unlimited duplicate calls to recover its answer.
- Quota/auth waits release worker slots. Cancellation terminates subprocess groups and reconciles pins and artifacts.

## 8. Recording, storage and scale-out

Capture must handle combined and separate video/audio formats, refreshed playback URLs, timestamp resets, offline transitions and reconnect gaps. Align clips using recorded media timestamps and wall-clock anchors, with calibrated chat lag; do not use file modification times as the only timeline source.

Keep raw segments on recorder-local storage. A materializer runs on their owning node and registers immutable candidate sources. Remote media/editorial workers consume these artifacts through the store interface. This removes the need for a shared raw-video filesystem when recorder nodes are added.

Live recording receives footage continuously into the rolling buffer, so bandwidth still covers the incoming stream. The service does not retain the full broadcast by default. Selected windows and completed clips have separate retention policies, while old unpinned segments expire. See implementation-plan section 3.5 for the database/file flow.

Retention proposals:

- Unpinned raw segments: ten-minute rolling window plus a hard byte budget.
- Pending candidate sources: protected by job references until completion, explicit cancellation or configured expiration. Start with a 24-hour age limit and separate count/byte budgets.
- Completed processing scratch: 24-hour recovery window.
- Ready/rejected review output: seven days, with visible expiry; approved output is protected until exported/archived or an explicit policy changes it.
- Chat evidence, logs and agent diagnostics: bounded age and byte budgets. Retain compact evidence instead of every chat message forever.

Coordinate segment pins, candidate registration and cleanup eligibility. Cleanup only acts within application-owned roots and skips active work. Storage exhaustion pauses admission safely; it must not silently erase approved clips or active sources. Back up PostgreSQL and durable assets off-host and test restoration.

Scale recording, media processing and editorial admission independently:

1. Add recorder nodes with explicit bandwidth/disk/channel budgets; lease a broadcast to one live owner.
2. Add CPU/GPU workers when processing queue age justifies them.
3. Move durable candidate/output storage to object storage for multiple hosts.
4. Keep subscription requests behind the account's admission controller. More hosts do not create more included model allowance. Never rotate accounts to evade limits.
5. Add coordinator failover through leases when operational need justifies it. Size PostgreSQL and history retention using measurements before adding another queue broker.

There is no fixed three-stream architectural maximum. Each deployment has configured resource, account and provider limits; scaling depends on measured headroom.

Use bounded per-stream/stage backlogs and fair scheduling across eligible streams. Relative heuristic scores from different input recordings are not directly comparable as global priorities. Expensive future ML inference stays in admitted workers, outside observer/recorder event loops; training is separate later work.

## 9. API, Discord and later frontend

FastAPI provides typed commands, OpenAPI, authenticated status and artifact access. Use bounded cursor pagination, idempotency keys for mutations and revision checks for reviews. Bind privately and use authenticated HTTPS or a private network for remote clients. Database/worker ports remain private.

| API group | Purpose |
|---|---|
| `/v1/streamers`, `/v1/sessions` | Configure monitoring, inspect observation freshness/capture intent and stop/pause assignments |
| `/v1/imports`, `/v1/jobs` | Run saved footage, inspect attempts, retry and cancel |
| `/v1/clips`, `/v1/artifacts` | Review revisions, edit metadata, download/preview with range support |
| `/v1/agent/status` | Auth mode/state, selected model, active work, quota pause/reset and observed usage |
| `/v1/events`, `/v1/operations` | Cursor-based history and explicit operational commands |
| `/health/live`, `/health/ready` | Minimal process/dependency status without secret diagnostics |

Discord and the frontend use the same application commands and database state. Discord is not a second scheduler or a separate agent memory store. Use service credentials for the bot and map permitted Discord identities/roles to owner actions. Credentials and login tokens never pass through chat messages.

Initial Discord commands: `/status`, `/clips`, `/pause`, `/resume` and `/retry`. Review messages can include short previews and approve/reject controls tied to immutable revision IDs. Deduplicate Discord interactions before mutating jobs. Report quota/auth failures clearly and notify only on meaningful state changes.

A natural-language Discord operator is later optional. Its tools read actual status, inspect approved diagnostic summaries and request allowed operations. It does not receive unrestricted shell access, silently change policy, expand limits or publish unapproved revisions. The local frontend can be added without replacing any of these backend contracts.

## 10. Deployment and operational behavior

Initial production stays on the current Windows machine after the local pilot. Validate local startup/recovery and process supervision there. The hosting-specific requirements below apply when components move to the cloud; they are not prerequisites for first local production. This section does not authorize container setup, a host purchase or deployment during planning.

Package FastAPI/Pydantic, PostgreSQL access/migrations, FFmpeg, yt-dlp, faster-whisper, OpenCV and the pinned Codex CLI. Preload transcription/face models. A GPU is optional until measured CPU throughput requires one; an actual transcription/render smoke test must verify CUDA libraries when enabled.

Run API, source observer, coordinator, recorder/materializer, media worker, editorial worker and Discord adapter as separate entry points. Host restart policies restore exited processes after reboot. Progress watchdogs must detect a running-but-stalled process and terminate it for supervised recovery; a container health label alone is insufficient.

Measure observer progress and last successful provider observation separately, plus fresh segment arrival, chat connection liveness, queue age by stage, frame/transcription progress, editorial account state, CLI failure category, disk pressure and reviewer acceptance. Quiet chat is distinct from a broken connection. An agent outage must not block the recorder event loop.

During database loss, capture has a bounded spool/ownership grace period, then stops if it cannot maintain a safe lease or storage budget. During deploys, drain jobs and stop process groups cleanly. On reboot, reconcile closed segments, pending detections, abandoned leases and incomplete artifacts.

A starting host sizing hypothesis remains roughly four vCPU and 8-16 GB RAM plus persistent SSD, to be benchmarked. At 3 Mbps, a stream transfers about 1.35 GB/hour before overhead; a ten-minute raw buffer is about 225 MB. Candidate retention, exports and backups require separate capacity. These are arithmetic examples, not a hosting quote or capacity guarantee.

One host can lose live footage during an outage. Recovery and backups do not recreate missing live video. Multi-host failover is a later availability improvement, separate from adding throughput.

## 11. Code organization and existing assets

Build in this workspace with feature boundaries and a public package API per feature:

```text
src/clip_factory/
  app/                    # Process entry points, validated configuration and wiring
  features/
    streamers/            # Watchlist, source observer, provider adapters and capture intent
    capture/              # Sessions, chat, manifests and source materialization
    detection/            # Replaceable signals/detector/ranker and candidate merging
    editorial/            # Evidence packets, agent adapter, policies and decisions
    processing/           # Transcription, framing, subtitles, render and checks
    jobs/                 # Claims, leases, attempts, retries and account admission
    clips/                # Revisions, review and artifact API
    storage/              # Stores, retention and reconciliation
    operations/           # Health, events and owner commands
    discord/              # Discord transport mapped to application commands
  infrastructure/         # Shared database/process runtime primitives
tests/                    # Fixtures, concurrency, editorial evaluation and recovery
deploy/                   # Deferred hosting work, not initial scaffolding
docs/                     # Plan and decisions
```

Use explicit interfaces where they separate implementations: `StreamProvider`, `ChatSource`, `MomentDetector`, `CandidateRanker`, `Transcriber`, `EditorialAgent`, `ClipRenderer` and `ArtifactStore`. Keep protocols with their owning features and select adapters only in application wiring. Keep constants/policies centralized by domain; per-stream overrides and implementation/model identities produce a versioned snapshot on each job. Keep API routes thin and application functions reusable by the CLI and Discord.

Preserve bounded source/signal/prediction/review provenance for later ML evaluation. Scores retain their producer and meaning; missing reviews or operational expirations are not negative quality labels. Future dataset preparation, feature extraction, training and evaluation stay separate from production inference. See implementation-plan sections 3.1 and 3.3 for substitution and learning boundaries.

The source reference is [gtavi-claudecode](https://github.com/Bodila51/gtavi-claudecode), reviewed at commit `dd95d393c6f74fe2ac14b0239f8826691e5dcb0e`. Reuse its media functions behind adapters and thin CLI wrappers, preserving required license notices. Package required code into the service or a versioned dependency. Production must not import from a user's Windows checkout path.

Existing gaps to address during adaptation: destructive `live.py` startup cleanup, in-memory pending detections, blocking clipping in the capture loop, modification-time alignment, source-URL-derived job IDs, working-directory-dependent paths, unbounded subprocess execution and repeated model loading. The new editorial worker replaces assistant-driven moment/title decisions; it does not repair these media/runtime gaps automatically.

`check.py` remains a source of technical checks. Its success without campaign rules does not establish permission, content suitability or campaign compliance. Metadata must preserve creator/source information even for imported local recordings.

## 12. Proposed milestones and acceptance gates for review

| Milestone | Work | Acceptance gate |
|---|---|---|
| 0. Local feasibility and editorial evaluation | Verify local subscription auth and runtime restrictions; define representative labeled cases (P0) | Real Codex output is grounded and schema-valid with measured usage; runtime restrictions are demonstrated |
| 1. One offline clip | Package required media functions, source contracts, editorial selection, rendering and bounded preview checks (P1-P2) | Saved footage reaches a reviewable clip or explicit rejection/review outcome without manual stage orchestration |
| 2. Durable offline service | Add PostgreSQL jobs/migrations, recovery, authenticated API and exact-revision reviews (P3-P4) | Duplicate submissions reuse matching work; interrupted work recovers; stale attempts cannot finalize |
| 3. Observer and one live stream | Persistent source monitoring/intent, recorder leases, rolling manifest, chat/audio proposals and durable materialization (P5) | Eligible capture starts without a new supplied URL; duplicate/stale observations, reconnects, gaps and pending sources are handled explicitly |
| 4. Discord controls | Private status, review and operational commands against shared state (P6) | Authorized actions work; duplicate interactions and stale revision approvals cannot duplicate or misapprove work |
| 5. Local unattended pilot | Storage budgets, progress watchdogs, fault injection and local recovery (P7) | Pass a 24-hour soak followed by a 72-hour pilot without unbounded growth or silent stalls |
| Later deployment and scale-out | Host feasibility, supervision, credential persistence, backup restoration, object storage and additional nodes | The actual host and remote workers pass access, recovery and ownership tests; capacity has no fixed three-stream cap |
| Later product extensions | Frontend, publishing, campaign submission and conversational operations | Approved revisions produce verified platform outcomes with explicit campaign and billing policies |

Follow the detailed P0-P7 sequence in the implementation plan. Test native rendering and Codex editorial output first. Local success does not prove hosted login, Twitch access or sustainable subscription capacity; those are explicit checks before a future deployment. Submagic stays a later comparison if output quality or effort warrants it; selecting subscription-based decision-making does not require purchasing another editing service.

Editorial evaluation uses the same permitted source recordings for each prompt/model revision. Include ordinary gameplay, quiet discoveries, reaction-heavy footage, in-game speech, scene changes and webcam movement. Label worthwhile moments and acceptable boundaries before inspecting model rankings. Track useful-clip yield, missed moments, context/payoff completeness, caption errors, crop acceptance, review effort and model invocations per accepted clip. A high score is not an earning prediction.

Operational tests must cover, as the corresponding local or deferred hosting capability is introduced:

- Concurrent claims, lease expiry, cancelled work and late CLI outputs.
- Worker crashes during transcription, model execution, render and artifact finalization.
- Quota exhaustion, unavailable model, expired login, unexpected API auth and interactive approval requests.
- Hard invocation limits, one-rerender limit and denied discretionary tools.
- Transcript/chat prompt-injection text remaining inert evidence.
- Recorder reconnects with separate audio/video, expired media URLs and timestamp resets.
- Observer startup on an already-live channel, provider errors/staleness, duplicate events, leadership loss and restart reconciliation.
- Adapter substitution, version compatibility, score semantics, stream-isolated detector state and fair admission under multi-source load.
- Database/store outages, pinned-source cleanup races and exhausted disk budgets.
- Owner-only Discord controls, duplicate interactions and stale revision approvals.
- Container/host restarts, auth persistence and backup restoration.

Initial latency target to validate: 95% of selected candidates ready for review within five minutes after post-roll on the benchmark workload while account quota and dependencies are available. Report quota/auth wait time and missed/deferred candidates separately. Sampled-frame model QA supplements technical checks and owner review; it is not a full video-understanding guarantee.

## 13. Campaign and publishing extension points

Preserve creator identity, source/broadcast offsets, attribution, rules version and exact approved revision. Later publishing needs a per-platform ledger with account, schedule, actual URL/status and reconciliation for ambiguous outcomes. A failed platform must not cause successful posts to repeat.

For paid campaigns, store rate/currency, eligible platforms and views, minimums, caps, fees, approval and submission deadline separately from platform ad revenue. The current Content Rewards terms require submission within thirty minutes of posting; re-check terms at implementation. API availability for submission must be verified rather than assumed. [Creator terms](https://contentrewards.com/terms).

There is no verified campaign or permission agreement with the streamer used in the initial sample. Our short demo format is not automatically eligible for platform monetization. This service first produces reviewable media; monetization and publishing need explicit source/account/campaign setup.

## 14. Remaining decisions

1. Confirm the owner's current ChatGPT subscription and available Codex model for local execution. Verify hosted login entitlement only if the authenticated worker later moves. Do not purchase or upgrade a plan before measuring the initial workload.
2. Keep initial production on the current machine. Choose cloud region/provider, remote storage and infrastructure budget only when a component migration is requested.
3. Choose the initial permitted provider/channel and the relevant production discovery/chat access.
4. Select the initial model/effort and acceptance rubric using the labeled evaluation set.
5. Set pending-candidate count/byte limits, expiry, approved-output retention, backup destination and alert routing.
6. Create the private Discord bot/server connection when its milestone is reached. Keep the local frontend deferred.

This revision changes the plan only. No authenticated agent has been started, no credits claimed, no API keys or subscriptions configured, and no hosted service deployed.
