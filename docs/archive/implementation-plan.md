# ClipFarm implementation plan

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../README.md) for current instructions.


Draft 2, status updated 21 November 2026. The sequence remains a planning reference; phase status below distinguishes implemented behavior from open acceptance gates.

Development is authorized through P4. The offline prototype and saved-source PostgreSQL/private API increment are implemented. [P2 evidence](p2-offline-pipeline.md) and the [P3/P4 service guide](../service-setup.md) distinguish tested behavior from full milestone acceptance. P0 local capability and public YouTube development-source checks passed; P2 quality acceptance and broader unattended-operation gates remain open. See [P0 evidence](p0-feasibility.md) and [local development](local-development.md) for the earlier increments.

This document turns the [service architecture](service-plan.md) into small, testable work packages. The original draft authorized planning only. Later user instructions authorize implementation through P4, including native PostgreSQL verification. P5 live capture, Discord, containers and deployment remain deferred.

The sequence is local first: prove one saved recording can become a reviewable clip, then add durable execution, live provider capture and operational controls. Initial production stays on the owner's current Windows machine after validation. Cloud hosting is optional later work, with backend components moved gradually. The [workflow comparison](workflows/clip-generation.md) shows how this replaces the assistant's interventions in the earlier iShowSpeed demo.

This revision incorporates the [modularity, observer and scalability review](reviews/implementation-plan-review.md). The user accepts the current heuristic detector as the starting point and requires replaceable modules for later machine learning. Improving highlight quality remains iterative work; no ML training or additional continuous model scanning is added to the initial scope.

## 1. Scope and decision status

| Decision | Status | Implementation consequence |
|---|---|---|
| One stream initially, expandable beyond three | Selected | Capacity belongs in configuration and recorder/worker admission, not a fixed channel limit |
| Initial production on the current Windows machine | Selected | The whole setup must operate locally; cloud services and containers are not prerequisites for initial production |
| Subscription-authenticated editorial worker | Selected approach | Start with the Codex adapter; prove local execution and limits before building around it |
| Ordinary code owns service operation | Selected | The model proposes edits; it does not schedule jobs, run FFmpeg or manage the database |
| Current heuristic detection as the first baseline | Accepted starting point | Encapsulate the existing signals and scoring; measure its misses without treating its score as editorial approval |
| Replaceable detection, ranking, editorial and media modules | Required | Typed public contracts and versioned configuration allow later ML adapters without rewriting capture, queues or API clients |
| Continuous source observation for live operation | Required capability | A deterministic observer watches configured channels and persists capture intent; it does not require the owner to supply each new live URL |
| Python, FastAPI, Pydantic, PostgreSQL and native media tools | Implemented local stack through P4 | Locked Python dependencies and native PostgreSQL integration checks; production resource and runtime gates remain open |
| Local proof before persistence and live operation | Proposed sequence | A small synchronous runner exercises the same feature interfaces that later workers use |
| Native local PostgreSQL or an owner-provided development database | Selected development dependency | Native PostgreSQL 18.7 exercised locally; no Docker or SQLite queue substitute |
| Discord, then a later local frontend | Selected direction | Both use shared application commands and authoritative service state |
| Deployment, frontend and publishing | Deferred | No host purchase, container files, social account connections or uploading in these work packages |

The first useful deliverable is a local MP4, its edit/provenance manifest and a review report. The first service deliverable adds restart-safe jobs and one live stream. Neither deliverable promises uninterrupted model access or automatic revenue.

## 2. Build order and dependencies

```mermaid
flowchart TD
    P0["P0: Local feasibility and evaluation cases"] --> P1["P1: Package foundation and saved-source import"]
    P1 --> P2["P2: One clip through the editorial and media pipeline"]
    P2 --> P3["P3: Durable jobs and recovery"]
    P3 --> P4["P4: Private API and revision review"]
    P4 --> P5["P5: Source observer and one live stream (YouTube development first)"]
    P5 --> P6["P6: Discord status and controls"]
    P6 --> P7["P7: Local unattended pilot"]
    P7 -. "separate later work" .-> Later["Optional cloud migration, scale-out, frontend and publishing"]
```

Complete a work package's checks before depending on its behavior. Ship small changes within each package rather than scaffolding every feature at once. P0 can expose a model or source-access blocker without preventing useful work on the offline media boundary. A blocker is recorded explicitly; it does not trigger a different billing route.

### P0. Verify the risky assumptions locally

**Current status:** local editorial capability enforcement, native timeout cleanup, fresh CPU/media checks and three real structured diagnostics passed on the pinned CLI. The owner selected public YouTube development; anonymous uploaded/live/category/unavailable checks and bounded retrieval passed. Twitch application setup and bounded authenticated metadata checks subsequently passed on 21 November; its adapter implementation remains P5 work. The [feasibility record](p0-feasibility.md) distinguishes tool-free model enforcement from whole-process OS isolation. Representative quality acceptance remains P2.

**Purpose:** establish that the chosen editorial runtime and input evidence can support the task before investing in a durable service.

Planned work:

- Inspect the existing sample artifacts and record a repeatable baseline. Keep the old checkout read-only; it is a reference, not a runtime dependency.
- Define a short editorial rubric: worthwhile event, sufficient setup/payoff, grounded title, gameplay/webcam framing, caption quality and uncertainty.
- Start an evaluation set with the existing sample, ordinary gameplay, a reaction, a quiet event, in-game dialogue and a scene/webcam change. Aim for the three approximately twenty-minute permitted sources proposed in the research when available. Mark missing coverage instead of claiming the short demo represents a whole stream.
- Verify the intended Codex CLI version, account mode, selected model, image evidence and schema-constrained final response on this machine. Use normal sign-in if needed when implementation begins. Do not inspect or export account tokens.
- Demonstrate that the candidate runtime cannot execute discretionary commands, access unrelated files or make unapproved external tool calls. Verify supported runtime restrictions, not just prompt wording. Record any platform-specific gap for the later hosted gate.
- Measure one bounded editorial selection and preview assessment: elapsed time, input size, observed usage and output quality. Do not infer a guaranteed daily allowance from a single run.
- Run a native transcription/render smoke check. CPU is the baseline until actual GPU transcription succeeds; the earlier CUDA fallback is a known environment issue.
- Define the source observer's status/intent contract and check the selected provider adapter's live, offline, category and unavailable responses before the live milestone. Keep this a bounded feasibility check; the continuous process and persistent watch state arrive in P5.

**Deliverables:** feasibility notes, evaluation rubric/case index, sanitized runtime capability report and a recorded decision on proceeding with the adapter. Prompt and schema examples stay small and versioned.

**Gate:** a real local call returns a grounded structured proposal from transcript plus frames, with the intended authentication and enforced permissions. An unavailable subscription model or missing restriction remains a visible unresolved gate. Hosted authentication and Twitch feasibility are tested again on a future host; local success does not establish them.

### P1. Establish the smallest reusable offline foundation

**Purpose:** remove working-directory and external-checkout dependencies without building the full service.

Planned work:

- Introduce the Python package, dependency/lock configuration and local formatting/type checks when development is requested. Pin tested tool versions and document FFmpeg and model prerequisites.
- Add validated domain policies and a configurable application-owned storage root. Resolve paths from configuration, not the current working directory or a contributor's Windows path.
- Define `ArtifactStore` and source-import contracts. Initially implement a filesystem store with opaque artifact IDs, content digests, attempt-local scratch and final manifests.
- Import a local recording with creator, original URL, broadcast reference if known, sample origin offset if known and media duration. Unknown broadcast offsets remain unknown; sample seconds must not be presented as original-stream seconds.
- Adapt only needed upstream transcription, scoring, cropping, subtitles, rendering and technical checks. Preserve MIT notices when copying code. Replace `sys.exit`, unbounded subprocesses and incidental CLI state with typed outcomes.
- Keep CLI commands thin over feature application functions. The initial runner is synchronous; its manifest supports reproducibility, not a substitute for the future durable queue.
- Define the stage contracts in section 3 as each stage is introduced. Select implementations only in `app` wiring from validated configuration. Keep raw features, detector proposals, ranking results and edit decisions separate; copying the upstream all-in-one CLI is not the module boundary.

**Likely feature ownership:** `storage`, `processing`, `editorial` source/evidence types, plus `app` wiring. Create additional packages only as behavior is introduced.

**Deliverables:** imported source manifest, reusable media adapter and a local command that can inspect/import a supplied recording without launching the editorial worker.

**Gate:** the same fixture imports from different working directories with stable content identity and preserved provenance. Repeating an import does not overwrite an unrelated source. A failed or cancelled subprocess leaves no registered final artifact.

### P2. Produce one clip without this chat orchestrating it

**Current engineering status:** static webcam-region estimation/react rendering, reusable bounded evaluation and source/evidence validation are implemented. Native encoding/inference interruption and configured resource admission checks also passed. Broader independent quality acceptance remains iterative. See [the completion record](reviews/engineering-completion.md).

**Purpose:** replace the actual manual interventions in the iShowSpeed sample with explicit code and bounded model decisions.

Planned work:

1. Transcribe the recording and extract timestamped visual evidence. Reuse the loaded transcription model within a process. Cache by source digest, model and processing-policy version.
2. Generate proposals through `MomentDetector`, initially backed by the existing transcript/audio heuristics. Rank eligible proposals through `CandidateRanker`, initially using the detector's own score with an explicit stable tie-break policy. Missing chat or replay heatmaps are marked absent. Keep source interval, raw signals and score semantics with each proposal. For a short offline sample, the entire bounded sample can be an editorial input; long imports need bounded windows and overlap handling.
3. Build a packet containing source identity, candidate context, transcript, sampled frames, signal evidence, allowed layouts and source credit. Start with the service plan's twelve-frame ceiling.
4. Invoke the real `EditorialAgent` implementation with fresh context and a deadline. Capture execution events separately from the final structured response. Tests can use a fake adapter; a successful end-to-end gate requires the real runtime.
5. Validate `keep`, `reject` or `needs_review`, selected bounds, evidence references, title/caption and crop/layout proposals. Model text never becomes a shell command or unrestricted filter expression.
6. Render a validated edit through fixed FFmpeg construction, generated ASS captions, crop validation and normalization. Keep `react` as an explicitly mapped native layout where supported; do not rely on stale skill examples naming another layout.
7. Check decoding, expected duration, 1080x1920 output for the initial profile, audio presence and caption/title bounds. A technically playable result still needs editorial assessment.
8. Assess sampled output frames alongside transcript/edit evidence. Allow one bounded replacement edit and rerender when budget permits. Prepare the review report, exact revision manifest and a playable file.

**Call budget:** selection and preview normally use two invocations. One revised preview can use a third. A schema correction also consumes this same three-call ceiling; it does not create a fourth call or guarantee room for a rerender. Exhaustion routes the result to owner review with the reason. A valid rejection requires no render or preview call.

The editorial decision must be grounded in the packet's actual content, not just its heuristic score or other metrics. Evaluate a high-signal ordinary-dialogue case and a quieter worthwhile case when supplied as candidates. The agent receives transcript/context and sampled frames; it does not continuously watch the full stream. An omitted candidate cannot be rescued by this downstream assessment, and sparse evidence must remain an explicit limitation.

**Deliverables:** one local execution report with all stage outcomes, decision/evidence artifacts, a finished clip for a kept candidate and a revision-specific review record. Rejected and uncertain cases are successful recorded outcomes too.

**Gate:** one command takes an imported recording through the full pipeline without manual candidate choice, title writing, edit-setting selection or stage-by-stage shell commands. Acceptable outputs are a grounded clip or an explicit reject/review result. The model need not reproduce candidate 1 or the old title. Demonstrate a known worthwhile fixture reaches a playable clip, and an ordinary/ambiguous fixture is not automatically forced into one.

Also replace the detector/ranker with test implementations through configuration and run the same downstream contract checks. Queues, capture, render construction and API schemas must not import concrete algorithm classes. A ranker returns candidate references and ranking evidence; it does not execute edits or silently change source bounds.

Before expanding, review the actual clip end to end. Sampled model frames cannot verify every caption, sound or transition.

### P3. Make the pipeline durable

**Purpose:** survive interrupted work and run bounded workers independently of the command that submitted a clip.

**Current status:** saved-source durable execution is implemented with native PostgreSQL migrations, source/command identity, leased/fenced stages, persistent invocation admission and separate submission/worker commands. The [service guide](../service-setup.md) records setup, observed checks and remaining recovery/resource gates. This is not a claim that the full gate below has passed or that P7 production operation is ready.

Planned work:

- Add PostgreSQL migrations for sources/candidates, jobs/attempts, artifacts, decisions/revisions, reviews, worker leases, account state and events. Add capture-specific tables with P5, not empty speculative models now.
- Implement short transactional claims, renewable leases and fencing tokens. Run media/model subprocesses after the claim transaction commits.
- Give each stage a versioned idempotency key. Commit completion and the successor job in one transaction. Separate deterministic caches from recorded model proposals; model reruns can produce different answers.
- Write attempt-scoped files, validate them, and publish only the database-approved winning revision. Recover crashes between file creation and database registration through reconciliation.
- Implement cancellation, process-group termination, bounded retries and explicit `waiting_quota`, `auth_required` and `blocked` states. Account-wide admission stops duplicate quota probes and releases idle worker slots.
- Persist invocation counts across crashes and manual retries. An ambiguous model attempt reserves its budget until reconciliation; restarting must not reset the ceiling.
- Add named byte/count/age budgets and retention protections. Active sources and approved revisions are excluded from ordinary cleanup.
- Persist the resolved pipeline/module versions with each job. Existing work keeps its original configuration snapshot; changing a detector or model applies to new work or an explicit reprocessing run. Reprocessing must not silently reset a candidate's editorial invocation budget or its approval state.
- Implement bounded per-stream and per-stage admission alongside global account/node limits. Use an explicit fair scheduling policy across eligible streams; a high-volume stream must not monopolize all processing slots. Keep recording capacity reserved independently.

**Database prerequisite:** use a native development PostgreSQL instance or an owner-provided development connection. Decide that setup when reaching this package. Queue integration checks must exercise PostgreSQL; an in-memory fake or SQLite does not establish its concurrency behavior.

**Deliverables:** separate submit/worker commands, migrations, observable job state and a local recovery procedure. Runtime data stays ignored and outside versioned examples.

**Gate:** concurrent workers produce one visible winning result; a stale worker cannot finalize after lease loss. Kill/restart during transcription, model output and render preserves sources and resumes or exposes the failure. Repeated submission reuses matching work. Approval remains bound to the exact revision.

### P4. Expose private commands and a review queue

**Purpose:** provide the interface Discord and the future frontend can share.

**Current status:** owner-authenticated local FastAPI routes, bounded multipart imports, job controls, registered artifact Range access, events/account state and exact-revision reviews are implemented and exercised against PostgreSQL. Docs/OpenAPI are disabled; minimal health routes remain public. See [API routes and verification](../service-setup.md). Frontend/Discord integration and broader acceptance work remain later milestones.

Planned work:

- Add FastAPI routes for imports, jobs, clip revisions, artifacts, review actions, events and editorial status. Add streamer/session routes with live capture.
- Keep routes thin over the same application commands used by the CLI. Return job IDs for long work rather than rendering inside requests.
- Bind locally by default. Add owner authentication before any remote client can connect; keep tokens out of URLs, diagnostics and media metadata.
- Serve artifacts through registered IDs with bounded pagination and HTTP range support. Never expose an arbitrary filesystem path endpoint.
- Make mutation keys and expected revision IDs explicit. Record approved, rejected and changes-requested reviews separately from successful processing.
- Separate process liveness, dependency readiness, capture state and editorial availability. Quota exhaustion is visible degraded editorial availability, not an invitation to restart a healthy recorder.

**Deliverables:** documented API examples and a working local review/download path using existing clients. No frontend is built here.

**Gate:** unauthenticated callers cannot read clips or mutate state; traversal attempts fail; a stale review cannot approve a newer revision. A quota wait is visible in status while other eligible media jobs can run.

### P5. Observe sources and capture one live stream (YouTube development first)

**Current status:** local P5 backend is implemented; [the verification record](reviews/p5-review.md) distinguishes bounded evidence, provider/chat limits and future operational work.

**Current authorization:** start and finish P5. The owner deferred P6 and P7 on 21 November 2026 and will delegate frontend implementation to a separate agent after P5. This workstream supplies backend interfaces and documentation only.

**Purpose:** replace manually supplied live URLs with continuous source monitoring, independent ingestion and durable candidate windows.

Planned work:

- Prove media resolution, chat transport and required provider credentials for the selected permitted channel locally before integrating the full recorder. Keep playback URLs short-lived and redacted. Distinguish absent chat access from a quiet channel.
- Implement `StreamProvider` and `ChatSource` adapters with canonical channel identity, online/category checks, backoff and reconnect handling. Keep transport details behind these boundaries.
- Add a supervised source observer entry point. Its modules live in `streamers`, with persisted watch state, observations and capture intent. Initially poll a configured watchlist using `online_poll_seconds`; future provider notifications can feed the same observation contract. No LLM call is needed to watch whether a channel is live.
- Separate observation from assignment: the observer records source facts and eligible capture intent; the coordinator reconciles intent against active sessions, recorder leases and capacity. Complete the observation/intent update atomically. Repeated observations, restarts and duplicate provider events must not create duplicate sessions for one broadcast.
- Treat a provider error as `unknown`, with last successful observation and staleness visible. Apply named confirmation/grace policies to offline/category transitions rather than turning every transient lookup failure into a recording stop. Reconcile periodically even when notifications are used.
- On startup, reload enabled channels and reconcile an already-running broadcast without asking for a new URL. On an eligible live transition, request capture; on confirmed end, disable or policy change, request a graceful drain and account for pending post-roll. An observer leadership lease prevents competing active owners after P3 persistence is available.
- Lease one capture session to one recorder node. Record append-only segment manifests with media timestamps, UTC anchors, reconnect epochs and discontinuities. Never clear a previous recording directory just because a URL matches.
- Keep recording/chat consumption independent of transcription, rendering and model execution. Persist detector state needed across restarts.
- Implement chat/audio proposals, overlap merging and configurable thresholds/cooldown. Start with named service-plan values and tune against labeled cases; loudness alone does not establish a good moment.
- Pin required pre/post-roll segments. Materialize an immutable source window on the recorder node, validate it, register it durably, then release the appropriate raw pins.
- Reuse P2-P4 for evidence, decisions, render and review. Pause candidate admission or capture explicitly when storage/backlog policy requires it.

**Deliverables:** a persistent observer watching the configured source, automatic eligible capture start/stop, one live stream feeding the review queue, and visible observation/session/chat/timing state with recorded miss/expiry reasons.

**Gate:** online/offline transitions, reconnects, separate audio/video and timestamp resets are exercised. Slow editorial work does not stop fresh segment arrival. Cleanup never removes pinned input. A candidate spanning an unavailable gap is rejected or marked incomplete, never silently assembled as continuous footage.

Observer checks also cover startup while a channel is already live, fresh live transitions, transient provider failure, category changes, confirmed offline, stale observations, duplicated events and observer/coordinator restarts. Zero free recorder slots leaves visible pending capture intent; it does not silently drop the source or launch beyond capacity.

Live detection remains a proposal generator. Evaluate missed quiet moments before deciding whether to add a low-frequency semantic scan; such a scan must have its own admission budget rather than run a model continuously.

Initial production selection is a configured watchlist, not unrestricted discovery. A later `StreamDiscovery` module can discover/rank streams within an approved creator/category policy and propose additions or automatic selection where the owner has configured that policy. It feeds the same observer and coordinator, not a second scheduler. The original skill's discovery command and URL-based `live.py` do not supply this persistent lifecycle by themselves.

### P6. Add basic Discord operations

**Purpose:** inspect and control the service without keeping this Codex chat open.

Planned work:

- Configure a private bot connection when this package starts. Map an explicit owner/user-role allowlist to `/status`, `/clips`, `/pause`, `/resume` and `/retry`.
- Use the same application commands and database state as the API. Persist interaction IDs before applying actions so duplicate deliveries are harmless.
- Send meaningful completion, quota/auth, stalled-work and storage-pressure events. Keep routine health polling out of the model worker.
- Include observer leadership/heartbeat, last successful source check, staleness, pending capture intent and active capture state in `/status`. A fresh observer heartbeat does not imply a healthy provider or recorder.
- Attach previews and exact-revision approve/reject actions. Redact diagnostics and never transmit provider credentials through chat.

**Deliverables:** owner-only Discord controls and concise operational messages with links/IDs that map back to service records.

**Gate:** an unauthorized interaction cannot control jobs; duplicate clicks do not duplicate work; old approval buttons cannot approve a replacement revision. Pause/resume semantics distinguish capture, candidate admission and editorial admission.

This package is a command adapter, not a conversational operations agent. A conversational layer can be evaluated later without replacing these commands.

### P7. Prove local unattended behavior

> **Note (22 November 2026):** this phase bundled the local process supervisor with the unattended pilots. When the owner deferred "P7 operational pilots", the supervisor was deferred with them, so `clipfarm start` launched only the API and scans and picks waited for manually started processes. The in-session supervisor and worker heartbeats are now implemented outside P7; boot-time supervision, fault rehearsals and pilots remain deferred.

**Purpose:** gather evidence that the backend operates without this chat directing each stage.

Planned work:

- Add progress deadlines, independent worker heartbeats and a local process supervisor with clean shutdown/restart behavior. Do not assume a running process is making progress.
- Track fresh media, chat connection health, stage queue age, attempt duration, account waits, disk budgets, detected/expired candidates and review outcomes.
- Rehearse database loss, full storage, missing model, login expiry, cancellation, recorder failure and stuck subprocesses. Document what stops, what continues and what the owner sees.
- Run a controlled 24-hour local soak, then a 72-hour pilot if results and source/account budgets allow. Record machine sleep and network interruptions; local operation cannot stay online while its machine is off.
- Record throughput and end-to-end latency separately from quota/auth waits. Test configuration with multiple replayed sessions to expose a hidden single-channel assumption, without claiming multi-host scale is proved.
- Create a local recovery runbook and verify a development database/assets restore. Hosted supervision, off-host backup design and host reboot tests remain later gates.
- Replay multiple observed channels and processing queues at configured capacity, including more than three registered sources. Verify fair admission, bounded pending work and stream-specific detector state. Kill/restart the observer and verify it resumes monitoring and reconciles capture without duplicate sessions.

**Deliverables:** pilot report, fault outcomes, measured capacity, retention evidence and recovery instructions.

**Gate:** no unbounded job/file growth, orphaned subprocesses or silent stalled stages in the pilot; faults produce bounded recovery or an explicit actionable state. The provisional five-minute processing target from the service plan is measured rather than assumed. Failure to meet it informs capacity and admission settings.

Passing the local pilot supports initial production on this same machine. Validate local process startup/restart, Windows subprocess cancellation, configured storage and restore procedures on the actual machine. Keep the working local configuration as the baseline; moving any component to the cloud is a separate later change, not a launch requirement.

## 3. Feature boundaries and handoff contracts

Create these boundaries as their packages are reached. Each feature exposes its public types/application functions from `__init__.py`; other features do not import internal adapters directly. Wiring belongs in `app`. Shared database/process primitives do not absorb feature business rules.

| Feature | Owns | Public handoff |
|---|---|---|
| `streamers` | Watchlist, provider identity, source observation and future discovery | Fresh source observation and persisted eligible capture intent |
| `capture` | Recorder epochs, chat ingestion, segment manifests and pins | Validated immutable source window |
| `detection` | Signal summaries, detector implementations, proposal merging and ranking | Versioned candidate proposals/ranking with evidence and uncertainty |
| `editorial` | Evidence packet, runtime adapter, rubric and validated decisions | Edit proposal or reject/review disposition |
| `processing` | Transcription, frames, crop proposals, subtitles and rendering | Media artifacts and technical check results |
| `jobs` | Stage admission, claims, attempts, retry/lease/account state | Fenced work claim and committed outcome |
| `clips` | Immutable edit revisions and owner reviews | Exact reviewable/approved revision |
| `storage` | Artifact registration/access, retention and reconciliation | Opaque artifact reference plus digest |
| `operations` | Health, events and owner application commands | Sanitized operational state |
| `discord` | Discord transport and identity mapping | Existing authorized application command |

Minimum contract fields to settle in P0-P2:

| Contract | Required fields and invariants |
|---|---|
| Source observation | Provider/channel identity, broadcast identity when available, live/offline/unknown state, category, observed/freshness timestamps and sanitized failure classification |
| Capture intent | Channel/broadcast reference, watch-policy revision, desired capture state, reason and observation version; node assignment remains the coordinator's responsibility |
| Source window | Source ID/digest, creator/URL, sample-to-broadcast mapping when known, duration, epoch/gap information and media artifact ID |
| Candidate | Stable identity, source reference, integer millisecond offsets, producer/version, signal references, score name/value/direction/meaning and completeness flags; identity is not its rank number |
| Ranking result | Candidate IDs, order, ranker/version, selection reasons and bounded admission outcome; preserve original detector scores separately |
| Evidence packet | Candidate/source digest, timestamped transcript/frames, permitted settings, prompt/schema versions and evidence IDs |
| Editorial result | Matching packet/candidate identity, disposition, bounded edit for `keep`, grounded title/caption, supporting evidence IDs and concerns |
| Render specification | Validated source interval, named layout, validated crop values, caption/title policies and edit digest; never executable model text |
| Clip revision | Immutable revision ID, source/edit digests, artifact IDs, technical result, sampled editorial assessment and review status |

Use integer milliseconds in stored contracts; FFmpeg adapters convert at the boundary. Store frame-derived timing tolerances as named processing policy. Model identity fields are checked against the parent job, not trusted as authority.

Version source, preprocessing, prompt/schema and edit policy separately so a title change does not require retranscription. Cache keys include the relevant versions. Old results remain auditable; changed inputs produce new revisions rather than mutating an approved one.

### 3.1 Replaceable modules

Use small typed Python protocols at real substitution points. Modules return validated data and typed outcomes; they do not own database transactions, launch successor jobs or reach into another feature's internals. Algorithm-specific dependencies stay inside adapters and are not required merely to import a feature's public contracts.

| Public boundary | Initial implementation | Later substitution | Fixed responsibility |
|---|---|---|---|
| `StreamProvider` | YouTube development adapter; later Twitch adapter | Another provider adapter | Canonical identity and source status/playback resolution; no recorder assignment |
| `ChatSource` | Selected chat adapter | Another chat transport | Timestamped chat evidence and connection state |
| `MomentDetector` | Current heuristic detector | Learned audio/visual/multimodal proposal model | Return source-bounded candidate proposals from explicit input evidence |
| `CandidateRanker` | Stable ordering of heuristic proposals | Learned relevance/quality ranker | Rank known candidates for admission without rewriting their edit plans |
| `Transcriber` | Resident faster-whisper adapter | Another speech model/runtime | Word/timing data with explicit model and language metadata |
| `EditorialAgent` | Subscription-authenticated Codex adapter | Another compatible editorial provider or evaluated ML-assisted implementation | Grounded keep/reject/review and edit proposals within the same validated contract |
| `ClipRenderer` | Native FFmpeg adapter | Another renderer supporting the required profile | Execute a validated render specification and return artifacts/checks |
| `ArtifactStore` | Local filesystem store | Object storage | Register/access immutable artifacts through IDs and digests |

The `detection` feature owns its detector/ranker protocols and implementations; `processing` owns transcription/rendering protocols. Shared contracts must not import concrete adapters. A deterministic classifier that only supplies a score can implement detection/ranking; it does not satisfy the full editorial contract unless it can produce all required grounded edit fields.

Validated configuration resolves `detector_id`, `ranker_id`, `transcriber_id`, `editorial_provider_id` and `renderer_id` through an explicit allowlist in `app`. Start with one real implementation per boundary. Do not build a general plugin marketplace, dynamically execute configuration code or scatter provider conditionals through jobs and API handlers.

Each stage records the applicable implementation ID/version, contract version, configuration digest and optional model/weights digest. A swap must either satisfy the supported contract or fail admission with a clear compatibility error. A future incompatible contract needs a migration/adapter, not silent coercion. Switching modules is an explicit configuration/development change, not hot replacement inside an active attempt.

Contract checks use a second lightweight test implementation to verify wiring, failure classification and downstream invariants. They prove replaceability without introducing an unrequested ML runtime. Replaying an existing artifact through a new detector/ranker is an explicit analysis run; it preserves old results and does not automatically publish or overwrite approvals.

### 3.2 Source observer lifecycle

```mermaid
flowchart TD
    W["Enabled watchlist and source policies"] --> O["Observer: scheduled provider checks"]
    O --> S["Persist fresh live/offline/unknown observation"]
    S --> I["Persist eligible capture intent"]
    I --> C["Coordinator: reconcile sessions, capacity and leases"]
    C --> R["Recorder: start, continue or gracefully drain"]
    R --> D["Captured footage feeds separate moment detection"]
    C -->|"no capacity"| P["Visible pending intent"]
    P --> C
    S -->|"unknown or stale"| U["Backoff, expose last good state and apply grace policy"]
    U --> O
```

The observer runs as ordinary supervised backend code, independent of the model worker and Discord. Its persisted state is authoritative; a process heartbeat alone is not evidence of a successful provider check. The coordinator remains the only owner of recorder assignment. Polling and later notifications share idempotent observation/intent handling, and reconciliation repairs missed transitions.

Observe source availability and category here. Observe actual footage/chat for moments in `capture`/`detection`. Do not make one indefinite LLM conversation responsible for either source monitoring or service recovery. This separation permits a later visual detector without replacing the source observer.

### 3.3 Future learning data and inference

Preserve enough bounded evidence now to support later experimentation: source/time identities, signal/features schema and extractor versions, detector/ranker scores with their semantics, admission/drop reasons, editorial outcomes, exact edit revision and owner review reasons. Add independently versioned reviewer labels rather than rewriting prior predictions.

The first implementation stores these as compact versioned stage artifacts and review records; it does not build a training platform. Raw feature arrays, model weights and datasets stay in ignored artifact storage. Dataset export must respect retention and mark missing/expired media explicitly; a label must not pin all recordings forever.

Later learning work separates dataset preparation, feature extraction, training, evaluation and production inference. Production adapters load an explicitly configured, compatible model artifact. They never retrain, download new weights or promote a model silently while processing clips. Run expensive training separately from reserved capture and inference capacity.

Keep rejected candidates and explicit owner feedback, subject to retention. A missing review, quota-expired candidate or technical failure is not a negative editorial label; owner approval is not a measured virality label. Evaluate missed moments on independently labeled source windows as well, because a dataset containing only heuristic-selected candidates inherits the detector's sampling bias. Split later training/evaluation by broadcast or creator as appropriate so overlapping clips do not leak across the split.

Scores are namespaced by producer/version and documented meaning. The initial heuristic score is relative to its input recording/window. Do not compare it directly across recordings, detector families or with an ML probability. A ranker must explicitly support/calibrate its inputs; until then, rank within a compatible source context and let the scheduler enforce fair cross-stream admission.

A future ML module first runs offline or in bounded shadow mode on already-materialized evidence. Shadow results are separate artifacts, consume an explicit resource budget and cannot trigger edits, consume production editorial allowance or overwrite decisions. Promote only after quality, resource and compatibility checks; rollback selects the previous tested configuration. Live semantic scanning and automatic model promotion remain deferred.

### 3.4 Scaling without coupling modules

Observation, recording, media processing and editorial admission have separate limits and progress signals. Expensive inference executes as a worker job, never inside the observer or recorder event loop. Use bounded per-stream/stage backlogs and an explicit fair scheduler so resource contention has a visible outcome.

Pass artifact IDs/digests and bounded metadata between stages; resolve node-local paths only inside the owning recorder/store adapter. A future CPU/GPU inference pool can consume the same jobs/contracts after its resource admission is implemented. Avoid requiring a global mutable model singleton shared by all streams; scope algorithm state to source/session/epoch and reuse loaded models only within an appropriate worker process.

Capacity can grow through configured channels and additional workers/nodes. Account quota, provider access, storage and hardware remain independent limits. Contract tests and multi-session replay demonstrate the intended seams locally; actual remote execution, object storage and failover still need the deferred scale-out proof.

### 3.5 Database and video storage

PostgreSQL owns metadata and service state: watch policies/observations, capture intent/sessions, segment timing/pins, jobs, artifact references/digests, predictions, revisions and reviews. Video/audio, transcript/frame payloads, large feature arrays and model files belong in the artifact store. Do not put whole recordings into ordinary database rows.

For a livestream, the recorder receives media continuously and writes roughly fifteen-second segments. Maintain a rolling ten-minute unpinned buffer plus the segments protected by active work, with a hard storage budget. Detection pins the required pre/post-roll; the recorder-local materializer waits for closed inputs, extracts a separate immutable source window, validates/registers it, then releases the relevant raw pins. Overlapping candidates can share protected raw segments until each durable source is ready.

Every received part of the livestream is downloaded over the network and temporarily written to disk. Continuous cleanup limits what remains: roughly the recent buffer plus protected inputs and selected source/output artifacts. A two-hour session therefore receives two hours of media, while it does not retain a complete two-hour recording by default. Downloading after detection alone would lose the earlier context. Raw-buffer length, pending-source retention and final-output retention are separate policies. The service plan's initial candidate/review expiry proposals remain subject to measured storage budgets.

```mermaid
flowchart LR
    Live["Continuous live media"] --> Buffer["Short rolling segments on recorder disk"]
    Buffer -->|"pin and materialize selected window"| Source["Immutable candidate source"]
    Source --> Clip["Rendered clip and review artifacts"]
    Buffer -->|"old and unpinned"| Cleanup["Delete within configured retention policy"]
    DB[("PostgreSQL metadata, timing and artifact references")] -.-> Source
    DB -.-> Clip
```

Retain pending candidates, review output and approved revisions according to their distinct protection/expiry rules. Cleanup checks live pins and artifact references, and reconciles crashes rather than assuming a file exists because a database row does. A future object store holds durable source/output artifacts; raw rolling segments remain recorder-local until deliberately materialized. Saved-file imports can start directly at source registration.

## 4. Verification and editorial evaluation

Verification grows with behavior. Documentation changes do not require installing the runtime. During implementation, prefer tests of failure boundaries and observed outcomes over tests mirroring internal functions.

| Area | Evidence required |
|---|---|
| Deterministic media path | Tiny permitted fixtures with known timing; real decode/render check and inspection of subtitles, crop and audio |
| Module contracts | Substitute detector/ranker/transcriber/renderer test adapters through configuration; incompatible versions or invalid results fail before downstream work |
| ML readiness | Prediction/feature/review versions remain distinct; unsupported score combinations fail; explicit reanalysis preserves prior decisions and approvals |
| Editorial parsing | Invalid/truncated response, wrong source ID, unsupported settings, out-of-bounds interval and prompt-injection evidence cannot launch an edit |
| Runtime wrapper | Separate events/final response, timeout/cancel cleanup, blocked approval, unexpected auth mode, quota pause and enforced tool restrictions |
| Durable execution | Real PostgreSQL concurrent claims, expired leases, duplicate submissions, crash between file/DB publication and late results |
| Live capture | Reconnect/epoch/gap fixtures plus a real selected-channel check; active source pins survive retention |
| Source observer | Already-live startup, offline/live/category transitions, unknown/stale provider state, duplicate notifications, leadership loss and restart reconciliation |
| Interfaces | Authentication, idempotent commands, artifact access and exact-revision review through API and Discord |
| Operations | Controlled fault injection, bounded storage and 24/72-hour pilot reports |
| Multi-stream admission | More than three replayed/registered channels with low configured capacity; bounded queues, fairness, no duplicate recorder ownership and isolated detector state |

Evaluate semantic quality separately from these correctness checks. Label worthwhile moments and acceptable boundaries before reviewing model output. Keep prompt-tuning cases separate from a held-out evaluation set. Compare the same cases across model/prompt changes and retain the previous baseline.

Measure useful-clip yield, missed labeled moments, setup/payoff completeness, title grounding, caption/crop acceptance, reviewer effort, elapsed time, observed usage and invocations per accepted clip. Do not use exact title text or the historic candidate number as a golden model answer. Confirm subjective release thresholds with the owner's rubric before the pilot; the plan does not invent a virality or earnings target.

The subscription route has a capacity budget rather than a guaranteed API-dollar rate. Record actual invocation/context usage, shared-account activity and quota interruptions; estimate sustainable admission from the pilot. Compute, storage and bandwidth are separate future hosting costs. More processing workers do not increase the account allowance.

## 5. Local production and later cloud migration

Initial production runs locally after the pipeline and pilot pass their gates. The API, observer/coordinator, recorder, workers, PostgreSQL and filesystem artifact store can all run on this machine with separate entry points and configuration. Do not introduce a cloud dependency merely to complete the first production setup.

When a cloud move is requested, write a migration work package for the specific components being moved rather than assuming the whole backend moves together. Preserve job ownership, configuration/model versions, database connectivity and artifact access across the boundary. Raw recording can remain local while remote workers consume materialized durable sources through a reachable store. No worker may depend on another machine's local filesystem path.

For each moved component, verify the chosen runtime's source access where relevant, normal subscription authentication where relevant, enforceable permissions, native codec/model performance, process supervision, backup/restore and reboot recovery. Validate operation across the new network boundary and retain a tested rollback to the previous configuration. Local success does not skip runtime-specific checks.

Future scale-out work adds object storage and remote processing after recorder-local materialization. Prove a second recorder node, remote worker, stale-owner fencing and configurable admission with actual nodes. Do not add a fixed maximum of three streams, shared writable account caches or account rotation.

Frontend, platform publishing, scheduling, monetization/campaign submission, external paid editing services, additional languages and conversational Discord operations remain separate proposals. Publishing will consume an exact approved revision and maintain a per-platform reconciliation ledger. No upload is included in the current implementation sequence.

## 6. Decisions to resolve at the relevant gate

| When | Decision or input | Default working position |
|---|---|---|
| P0 | Available subscription model and enforceable local runtime permissions | Verify intended Codex route; block model admission on mismatch |
| P0-P2 | Evaluation sources, owner rubric and useful-clip acceptance | Reuse the short demo only as a functional baseline; add representative cases |
| P1 | Python/tool versions, storage location and model footprint | Use tested pinned versions and configurable ignored runtime storage |
| P1-P2 | Stage contract versions and initial implementation identities | Heuristic detector/ranker, native media tools and Codex editorial adapter; configuration-selected modules |
| P3 | Local PostgreSQL provisioning/connection and development credentials | Native installation or supplied development connection; no Docker setup now |
| P5 | Initial permitted provider/channel, category policy and chat/discovery access | One explicitly configured channel; no automatic streamer selection in production |
| P5 | Observer freshness, backoff, offline confirmation and category-change grace | Named watch policies; unknown does not mean offline; capacity ownership stays with the coordinator |
| P6 | Discord bot, owner identities and alert destination | Private allowlisted controls |
| P7 | Candidate budgets, pilot quality threshold and local process supervisor | Tune using measured evidence, then record named versioned settings |
| Later cloud migration | Host, budget, region, container choice and availability target | Decide only when moving selected components; local production does not depend on these choices |
| Later ML | Model family, feature schema, training labels, resource budget and promotion criteria | Collect bounded provenance/feedback now; evaluate a replacement before enabling it |

These decisions do not block writing the plan. Resolve each before its dependent implementation or real external operation; continue independent work where possible.

## 7. First implementation increment

When implementation is requested, start with P0 and the minimum P1/P2 slice needed to take a saved recording through a real bounded editorial decision, native render, checks and review report. The result should be inspectable before queue, API or live-capture work expands.

Completion of that increment means there is either a reviewable clip from a worthwhile case or a correctly explained rejection/review outcome, with source attribution and no manual title/candidate/edit orchestration. It does not mean the 24/7 service is finished. This document and the workflow diagrams are the deliverables of the current planning task.
