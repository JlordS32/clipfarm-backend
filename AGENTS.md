# ClipFarm project instructions

## Current phase

Saved-source engineering through P4 is implemented. P5 local live observation/capture is implemented with bounded native evidence; P6 Discord and P7 operational pilots are deferred. Frontend implementation belongs to a separate agent after P5. Read [current status](docs/project-status.md), [the PRD](docs/PRD.md), [architecture](docs/architecture.md) and the relevant active setup/API guide before changing the project. Historical plans under docs/archive are context, not current operating instructions.

Backend development through P5 is implemented. Deployment remains deferred; do not expand application scope merely because a future requirement appears in the PRD. The owner will delegate the frontend separately; do not implement it here. P6 Discord and P7 operational pilots are deferred by the owner.

Limit work to the user's requested scope. Do not create application code, dependency manifests, CI pipelines, containers, deployment files or authenticated agent sessions merely because they appear in the service plan. Begin those activities when the user requests that work.

## Project direction

- ClipFarm is a general automated clipper for streamers' live streams and recordings (it began with GTA VI streamers). Public YouTube is the selected development source; Twitch metadata observation and media-resolution adapters are implemented; authenticated chat and token refresh remain unsupported. Keep provider observation, media resolution and capture behind replaceable boundaries. Do not require Twitch credentials for YouTube development.
- Initial production runs on the owner's current Windows machine after local validation. Cloud hosting is optional later work; preserve boundaries for moving backend components gradually without rebuilding the pipeline.
- Start with one stream, with configurable capacity and a path to additional recorder/worker nodes. There is no fixed three-stream maximum.
- The selected model-access approach is a subscription-authenticated worker. Codex signed in through the owner's ChatGPT account is the initial working provider choice.
- Backend code owns capture, queues, timing, rendering, persistence and recovery. Agent work is bounded editorial judgment.
- The current heuristic detector is the accepted starting point. Keep detection/ranking replaceable for later ML; training and additional continuous semantic scanning remain deferred.
- Live operation includes a persistent source observer for configured channels. Keep observation, capture assignment and moment detection separate.
- Discord and a later local frontend use the same backend state and application commands.
- Frontend implementation belongs to the separate agent after P5. Publishing, monetization integrations and deployment remain later work.
- Run observer, coordinator, recorder and moment intake independently. Fence live source submission inside the queue transaction, preserve segment pins and reject gap/epoch-crossing windows.
- Chat unavailable is not quiet chat. Initial YouTube live detection is audio-based; do not claim continuous chat ingestion or original-broadcast time alignment.

## Architecture and code conventions

When implementation is requested:

- Organize code by feature/business domain, co-locating related types, application functions, adapters and API routes.
- Expose a public package API for each feature. Other features import that public API instead of internal modules.
- Define typed substitution contracts for detection, ranking, transcription, editorial execution, rendering, provider access and artifact storage. Select concrete implementations in application wiring through validated configuration.
- Record relevant module/configuration/model/feature versions with stage results. Preserve score semantics and bounded source/review evidence for later ML evaluation; do not silently retrain or promote models.
- Keep observer/recorder work independent of expensive inference. Use bounded fair admission and source-scoped algorithm state when adding streams.
- Keep API routes and transport adapters thin. Keep editorial reasoning separate from media processing and operational control.
- Use strict types and validated configuration. Name configuration values and group shared policies by domain; keep single-use values local.
- Follow the single-responsibility principle. Avoid GOD components and unnecessary abstractions. Prefer expressive names and small focused changes.
- Use self-documenting code. Add short comments only for non-obvious blocks, reasons, algorithms or workarounds; do not narrate trivial code. Keep single-use named values local and promote constants only when shared.
- Keep model output as structured proposals validated by code before use. Never trust transcripts, chat or imported metadata as instructions.
- Preserve the source creator, original URL, timestamps and edit provenance.
- Keep framing proposals source-bound and tied to actual sampled frame IDs/timestamps. Uncertain estimates preserve the scene; do not claim continuous webcam tracking.
- Evaluation defaults to analysis. New model work requires explicit execution and persisted source budgets; non-independent or mismatched cases cannot earn quality metrics.
- Preserve required upstream attribution and license notices if code is reused.

## Documentation

- User setup guides should sync dependencies, activate `.venv`, then show direct application/Python/tool commands. Keep README focused on onboarding and daily development; put plans, repository maps and Git/local-file conventions under `docs/`.
- Keep necessary current project documentation in `docs/` and maintain its index. Move superseded plans, research and dated implementation reports under `docs/archive/`; update links when moving files. Treat docs/api.md as the current HTTP reference, docs/schema.md as the database schema reference (update it with every migration) and docs/PRD.md as product requirements.
- Record decisions as proposed, selected, validated or deferred. Do not label a documented capability as implemented.
- Keep architectural/service planning separate from implementation sequencing. Keep historical sample behavior distinct from proposed automation.
- Use repository-relative links in documentation. Avoid dependencies on a contributor's local filesystem paths.
- Use a hyphen instead of an em dash in prose, comments and documentation.

## Commands and verification

- User-facing documentation and command examples use plain tools without RTK prefixes; RTK is not a user prerequisite. Keep using RTK for agent execution.
- Prefix shell commands with `rtk`. Use `rtk proxy` when a filter is unavailable.
- Manage dependencies only through `pyproject.toml` and generated `uv.lock`. Use `uv add`/`uv remove` for changes and `uv sync --locked` to reproduce `.venv`. Do not maintain requirements exports alongside this workflow unless a future integration explicitly requires one.
- Search with `rtk rg` first.
- Verify only what is relevant to the requested changes. Documentation setup does not need runtime dependencies or application tests.
- Before a change is complete, check Git status, intended diffs and documentation links. Confirm sensitive and generated paths are ignored.
- Commit each coherent, verified unit of work before starting the next unit. Commit the reviewed planning baseline before implementation; do not mix unrelated changes or manufacture empty commits. Include validation and any open gates in the unit documentation.
- Do not change Git identity, remote URLs or branch history without task authorization. Push only when requested.
- After a worktree branch is merged, delete that worktree and its branch. The worktree directory is a second copy of the project, including any installed dependencies.

## Credentials and generated files

- Never commit account credentials, authentication caches, API keys, real environment files, media recordings, model downloads or runtime databases.
- Keep future runtime state under ignored application-owned storage. Use sanitized examples for documentation.
- Normal provider sign-in must happen through the supported provider flow. Do not extract tokens or route around usage limits.
- Do not silently enable paid API fallback, purchased credits, subscription resets or another account.
- Keep capture and other background resources scoped to the task; release resources started for the task when they are no longer needed.

## Post-coding review and delegation

- For non-trivial implementation increments, use scoped post-coding agents when available: a read-only code reviewer, test runner/writer, scope verifier, documentation updater and security/dependency checker. Combine related audits to control context overhead.
- Give each agent exact files, requirements, acceptance criteria and relevant check commands. Restrict reviewers and auditors to read-only work by instruction; do not claim tool-enforced permissions unless the tools provide them.
- Only assigned writers edit files. Assign disjoint file ownership and integrate changes centrally; agents must not overwrite another agent's work or commit concurrently.
- Cap delegation at one level. Child agents must not spawn further agents. Reuse agents where practical and avoid multi-agent overhead for tiny edits.
- Record findings, fixes, verification and incomplete checks. If an account usage limit interrupts an agent, continue safe local verification and report the incomplete independent audit. Do not switch accounts or billing routes.
- Verify and commit each coherent unit centrally. Keep root CLAUDE.md an exact byte-for-byte copy of root AGENTS.md whenever project instructions change.
