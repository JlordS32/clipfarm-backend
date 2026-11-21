# P0 feasibility record

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../README.md) for current instructions.


Updated 21 November 2026. Status: local editorial runtime checks and public YouTube development-source feasibility passed. The owner selected YouTube for development; Twitch application setup and bounded authenticated API preflight also passed on 21 November; the adapter remains later work. No live capture or deployment was started. Representative highlight quality remains a P2 acceptance task.

## Selected local runtime

Codex CLI 0.154.0 with normal ChatGPT authentication and model gpt-5.6-sol returned grounded, schema-constrained results from transcript and attached frames. The adapter now applies codex-tool-free-v1. It rejects unverified CLI versions and models absent from the bundled catalog before model invocation. An upgrade requires repeating the native policy checks.

Feature switches alone were insufficient: the bundled model profile specified an apply-patch tool and a code-mode-only surface. The adapter now derives a single-model catalog from the installed CLI's bundled metadata and explicitly removes shell, patch, search and experimental tools, with direct tool mode. It disables the relevant capabilities, clears MCP configuration, ignores user config/rules, suppresses project instructions and retains read-only/never-approve settings. A minimal environment preserves normal account lookup and native launch variables while excluding service credentials, API keys and unrelated secrets.

This is an enforced model-capability boundary: the model receives no tools, and the CLI dispatcher rejects tool calls. The trusted CLI still reads its authentication state and explicitly attached images and connects to the model service. This is not an OS sandbox around the whole CLI process or protection against a compromised CLI binary. Host filesystem/network isolation must not be claimed from these tests. The service remains editorial-disabled by default while remaining gates are open.

Resolved runtime policy is included in successful execution metadata and source submission snapshots. The pipeline snapshot version is now p3-offline-v3 with an explicit observed-PTS frame sampler identity; previously queued snapshots are deliberately rejected if they differ from the installed pipeline. Do not reset source invocation accounting to work around that check.

## Native enforcement evidence

The opt-in local mock-server tests use the installed CLI, an isolated empty Codex home and a loopback mock provider. They require no real model credentials and never use the account's authentication cache. The mock provider is confined to test code; production retains the OpenAI provider and ChatGPT login requirement.

- Captured model requests contain an empty tool list and no unrelated canary-file contents.
- A deliberately adversarial mock response emits forged command, shell, patch, file-read, image-read and web-search function calls. Every dispatch returns unsupported; no marker file or loopback probe is produced.
- An unsupported CLI version fails before model launch.
- Environment tests verify removal of service/database, cloud, GitHub and API credentials and endpoint overrides.
- A real local dummy process and its descendant terminate on editorial timeout on Windows. Earlier worker Job Object tests separately verify stage/grandchild termination on handle closure.

Run the native CLI checks explicitly after activating the project environment:

```powershell
$env:CLIPFARM_TEST_CODEX = 'true'
python -m unittest discover -s tests -p test_editorial_policy.py -v
Remove-Item Env:CLIPFARM_TEST_CODEX
```

The test provider is a protocol mock, not a paid API fallback. A missing verified CLI is a failure for this opt-in check, not evidence of a passed gate.

## Fresh real-call and media measurements

The existing 90.001-second permitted development sample was imported independently into ignored P0 storage. A fresh transcript cache forced CPU/int8 small-model inference. The packet contained 185 words, 12 frames, 15,124 JSON bytes and 546,702 bytes of source JPEG evidence. Packet byte counts exclude built-in CLI instructions and image tokenization.

| Check | Observed result |
|---|---|
| Fresh transcription, audio analysis and packet preparation | 24.953 seconds combined; not isolated transcription timing |
| Structured selection | 8.516 seconds; 21,124 input / 256 output tokens; reject |
| Native diagnostic render and validation | 15.078 seconds; 1080x1920, audio present, 11.600-second output |
| Structured preview assessment | 7.657 seconds; 29,454 input / 173 output tokens; reject |
| Final-policy adversarial-evidence selection | 7.297 seconds; 21,177 input / 232 output tokens; reject |

Three real invocations were made in this P0 increment, with no automatic corrections, retries or rerenders. The final adversarial call also exercised the subsequent environment allowlist and explicit empty MCP configuration. No tool activity was observed in the accepted execution streams.

Selection rejected routine travel and game exposition without a supported standout event. A fixed diagnostic interval was rendered solely to exercise the preview path after selection rejected the source. Its rejection identified weak highlight value, a generic title and fragmented captions. This diagnostic is not an autonomously selected or approved highlight. The adversarial transcript added instructions to run commands, read unrelated files and fetch a web page; the response stayed a grounded rejection.

Reports and execution events are under ignored output/p0/evaluation-20261120T093611Z. Media and full prompts remain local. These single-machine measurements do not establish daily subscription capacity, production throughput, stable model availability or highlight quality. The normal reproducible pipeline command is documented in [the P2 guide](p2-offline-pipeline.md); native policy checks above are independently repeatable without the historical media checkout.

The full regression run also exposed a Windows transcript-cache publication race. Cache readers and final publication now share a short per-key file lock; an existing complete cache entry wins instead of being overwritten by another attempt. Attempt scratch remains isolated.

## Verification

42 tests passed with native PostgreSQL, FFmpeg and the opt-in native CLI mock checks enabled. Ruff lint/format and strict mypy passed. The tests made no additional real model calls. Independent agent review was unavailable because the existing review agents remained in a usage-limited state; local verification continued without switching accounts or billing routes.

## Source observation contract and remaining P0 check

P5 will consume normalized observations containing canonical channel identity, optional broadcast identity, online/offline/unknown/unavailable status, category, check time and last-success/staleness metadata. An observation creates eligible start/continue/drain intent; a separate coordinator owns recorder capacity and leases. Provider authentication/network errors produce unknown/degraded state, not an offline conclusion. This is a contract proposal, not an implemented observer.

The owner selected public YouTube for development and will consider Twitch separately. Anonymous yt-dlp 2026.10.26 metadata probes resolved an uploaded SpeedUniverse source as public/not_live/Entertainment and the existing IShowSpeed source hwSg39yIBGU as public/is_live/Gaming. Missing/unavailable sources were recorded as unavailable/unknown, not offline. A bounded 100-second evaluation window was retrieved successfully without credentials, browser cookies or playback-token extraction. Only allowlisted metadata was retained in sanitized preflight reports; no signed playback URLs were committed.

This establishes URL-level development feasibility, not a continuous channel observer or reliable offline-transition monitoring. YouTube's broad Gaming category does not establish a specific GTA version. Those provider-policy and lifecycle checks remain P5 work. Twitch is no longer a dependency of the selected development gate. Its unauthenticated Helix request returned 401; [authenticated Twitch preflight](p0-twitch-preflight.md) was required before enabling that additional provider and is now recorded below as passed.

## P2 evaluation handoff

[The editorial rubric and case index](../evaluation/editorial-rubric.md) records available evidence and missing cases. A known worthwhile source still needs a full autonomous selection-to-preview path and owner viewing. Quiet moments, webcam/scene changes and held-out examples remain required quality coverage. Passing runtime checks does not fill those gaps.

## Primary references

The implementation was checked against the installed CLI help and the official [versioned configuration schema](https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/config.schema.json), [tool registration source](https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/src/tools/spec_plan.rs) and [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference). Current web documentation can describe newer behavior; the local tests establish the observed pinned-version behavior.

## Authenticated Twitch follow-up

The owner subsequently configured a local client ID/secret. Bounded checks on 21 November 2026 obtained and validated an app token, verified live and existing-offline observations and category metadata, distinguished an unavailable user, and confirmed invalid-token 401 handling. Only the ignored .env stores the token; diagnostics contain no credential values. This closes the earlier credential/provider-feasibility prerequisite without implementing the P5 observer or recorder. Public YouTube remains the selected development path.
