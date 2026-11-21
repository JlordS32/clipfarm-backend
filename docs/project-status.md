# Project status

Updated 21 November 2026.

## Current phase

P5 local live observation, fenced recorder assignment, bounded rolling capture and automatic source-window intake are implemented. See [P5 setup](p5-live-service.md), [verification](reviews/p5-review.md) and the [frontend handoff](frontend-backend-handoff.md). The owner will delegate frontend implementation separately; P6 Discord and P7 operational pilots are deferred.

Remaining saved-source engineering is now implemented: automatic framing/react layout, bounded evaluation, real media/inference fault recovery and configurable resource admission. See [the completion record](reviews/engineering-completion.md).

P3/P4 saved-source service implementation is present: PostgreSQL durable jobs, separate worker processes, a private local API and exact-revision review. See [the service guide](p3-p4-service.md) and [implementation review](reviews/p3-p4-review.md).

P0 local tool-free editorial checks and public YouTube development-source feasibility passed. The owner selected public YouTube for development. Twitch credentials and bounded authenticated API checks are now complete; Twitch metadata/media adapters are implemented; authenticated chat and token refresh remain unsupported. The owner watched the autonomous 37.567-second GTA RP clip and gave positive initial feedback on 21 November. Representative independently labeled quality coverage and long-duration operational checks remain open; static framing and bounded native recovery/resource checks are complete. See [the acceptance ledger](reviews/acceptance-gates.md) and [follow-up checklist](todo.md). See [P0 evidence](p0-feasibility.md). Real editorial work is disabled by default in the service. Live capture is now implemented locally. Frontend belongs to a separate agent; Discord, operational pilots, publishing and deployment remain deferred. The entries below retain the earlier setup/planning history; their deferred-work lists describe those earlier increments.

## Repository setup

- The project workspace is `ClipFarm`.
- Git was already initialized. `origin` is configured as `https://github.com/JlordS32/ClipFarm.git`.
- Root project overview and agent instructions are present.
- Documentation is organized under `docs/`.
- Git ignore rules exclude credentials, generated media, downloaded models, caches and runtime state.
- Editor and line-ending conventions are present.
- No commits or remote pushes have been made as part of setup.

## Design decisions recorded so far

- Target GTA VI streams, initially one stream, with expandable capacity.
- Run initial production on the current Windows machine after local validation. Cloud migration is optional later work and can move backend components gradually.
- Use a subscription-authenticated agent worker for editorial judgment; Codex is the initial working provider choice.
- Keep capture, job state, media processing and recovery in ordinary backend code.
- Plan Discord controls and a later frontend against the same backend.
- Accept the existing heuristic detector for the first version, with replaceable modules for future ML.
- Include continuous source observation, automatic configured-channel capture lifecycle and bounded fair multi-stream admission in the live-service design.

These decisions guide the service-plan review. They are not evidence that the service exists or that hosted subscription execution has passed a feasibility test.

## Planning completed in this task

- [Implementation draft](implementation-plan.md) with P0-P7 work packages, dependencies, proposed feature contracts and acceptance checks.
- Local saved-recording proof before durable jobs, API review, live Twitch capture, Discord and unattended pilot work.
- [Workflow diagrams and intervention mapping](workflows/clip-generation.md) comparing the saved iShowSpeed sample with the proposed service.
- Historical sample claims checked against the upstream walkthrough, source/candidate metadata and edit manifest. The media pipeline was not rerun.
- Documentation links and phase descriptions updated. No code, dependency installation, authenticated runtime or background service was created for planning.
- [Modularity and observer review](reviews/implementation-plan-review.md) incorporated into implementation draft 2: explicit substitution contracts, versioned outputs, future learning-data boundaries, observer lifecycle and database/video-storage separation.

## Deferred work

- Review and settle the service architecture.
- Review the implementation draft and resolve gate-specific choices when their work packages begin.
- Choose and install implementation dependencies.
- Create application code, tests, CI, database schemas or infrastructure configuration.
- Configure agent authentication, model usage or Discord accounts.
- Perform hosted feasibility tests, container work or deployment.
- Add publishing and campaign integrations.

Next step: review [the implementation plan](implementation-plan.md). When development is requested, begin with local feasibility and the minimum saved-recording-to-clip increment. Hosting and deployment remain deferred.

## First development increment

Source import, immutable artifact storage and native media inspection are implemented with a thin CLI. See [local development](local-development.md) and [P0 feasibility](p0-feasibility.md). P0 is not passed; P1 is in progress, with media adapters still outstanding. Earlier planning-only statements above describe the documentation task, not this new development increment.
