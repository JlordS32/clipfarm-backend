# P2 offline pipeline

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../README.md) for current instructions.


20 November 2026. Status: offline prototype implemented and exercised. The remaining saved-source engineering now includes conservative automatic framing, safe react rendering and bounded evaluation. Representative labeled quality acceptance remains open; see [the engineering record](reviews/engineering-completion.md). This is not a deployed or unattended service.

## P0 follow-up

The newer [P0 record](p0-feasibility.md) validates the pinned tool-free runtime and records fresh real-call/media measurements. The old permission and future-P3 statements below describe the original P2 increment; durable jobs and the private API now exist as documented in [the service guide](../service-setup.md). Positive-case quality, framing and owner acceptance remain open.

## Run locally

Activate the project environment in each new terminal, then invoke ClipFarm directly.

Python 3.12+, FFmpeg/FFprobe and a normally authenticated Codex CLI are required. The tested CLI version is 0.154.0. No API key or paid API fallback is configured by the application.

```powershell
uv sync --locked
.\.venv\Scripts\Activate.ps1
clipfarm recording.mp4 --creator creator --source-url https://example.com/broadcast --store output/artifacts --make-clip --model gpt-5.6-sol --work output/runs
```

Choose an explicit model from the current account's CLI catalog. `gpt-5.6-sol` worked locally during development; model availability is not guaranteed across accounts or time. Unsupported models fail visibly rather than silently switching providers. Without `--make-clip`, the original import-only CLI behavior remains available.

The prototype accepts recordings of at most 120 seconds. Longer recordings need source-window materialization, not an unbounded model packet. There is no live observer, durable queue or automatic publishing in this increment.

## Stages and boundaries

| Stage | Implementation | Handoff |
|---|---|---|
| Source import | Existing import feature and filesystem store | Immutable media digest and creator/source manifest |
| Transcription | `Transcriber` with resident CPU/int8 faster-whisper | Versioned timestamped words; cache keyed by source/model/runtime policy |
| Detection/ranking | `MomentDetector` and `CandidateRanker` | Non-overlapping proposals with source digest, producer and relative score semantics |
| Evidence | Bounded source frames, words, credit and candidates | Stored packet with explicit evidence IDs |
| Selection | `EditorialAgent`, initially Codex | Structured keep/reject/needs_review and grounded edit proposal |
| Validation | Independent schema, source bounds, layout and evidence checks | Validated render inputs; model text never becomes a command/filter |
| Render | `ClipRenderer`, initially FFmpeg | 1080x1920 MP4, ASS title/word captions and normalized audio |
| Preview | Up to six source frames and six output frames | Schema-constrained accept/reject/revise/needs_review assessment |
| Review output | Immutable clip artifact and JSON report | Exact artifact digest, decision, source credit, post caption and owner approval=false |

Concrete dependencies are wired in `app/cli.py`; feature consumers use public package APIs. Preparation, editing, model transport and media rendering are separate modules. A replacement detector/ranker must preserve the data contract; the baseline ranker refuses incompatible producers or mixed-source relative scores.

The detector adapts the upstream transcript/loudness heuristic, with short-source smoothing guards and explicit source identity. Chat and replay heatmaps are not supplied by this local-file CLI. Required upstream attribution is retained in [the third-party notices](../../THIRD_PARTY_NOTICES.md). The original Windows checkout is not a runtime dependency.

## Execution and review rules

- Reject/review results do not force a video to be produced.
- One schema/validation correction may consume another call. Selection, correction and preview share a maximum of three invocations; at most one automatic rerender is allowed.
- A repeated revision request after the limit becomes needs_review. Model acceptance is still not owner approval.
- Source and rendered-frame IDs are distinct, with rendered timestamps mapped back to source time for preview context.
- FFprobe checks dimensions/duration/audio; FFmpeg decodes the entire output before registration. Native adapters are tested independently from orchestration stubs.
- Model event streams and final JSON are separate. Observed token usage, model, prompt version and elapsed time are stored per successful invocation. Unexpected tool activity fails result acceptance.
- The Windows npm launcher runs through Node directly rather than passing model/path arguments through cmd.exe. Prompt transport explicitly uses UTF-8.
- The adapter checks ChatGPT login status, removes common API-key variables, ignores user config/rules, disables discretionary tool features and uses a read-only sandbox. This is not proof of complete unrelated-file/network isolation. That P0 gate remains open before unattended use. Event inspection detects unexpected activity after execution; it does not replace external permission enforcement.

Work directories hold packet, transcript cache, frames, schemas, execution events, final responses and a review report. `output/` and the virtual environment are ignored by Git. P3 still needs durable invocation accounting, restart/retry ownership, retention and artifact reconciliation; manually starting another development run is a new evaluation, not a production retry mechanism.

## Verification evidence

- Fifteen tests passed, covering invalid intervals/identity/evidence, invalid layouts, bounded orchestration/revision counts, rejected candidates skipping render, event/usage separation, UTF-8, artifact safety, cited-frame retention and native rendering/decoding.
- Ruff and strict mypy passed.
- Fresh CPU transcription of the existing sample succeeded. FFmpeg decodes audio into samples before Whisper, avoiding an observed PyAV metadata-argument compatibility error.
- Real subscription-backed calls returned schema-valid selection and preview results. Injected instructions in a synthetic evidence packet were rejected, with no tool calls observed. This is an injection smoke test, not a complete permissions audit.
- Evaluation of the original 90-second source produced a valid rejection for routine game dialogue. Another development evaluation tentatively kept sample seconds 68.41-79.99 and rendered an 11.58-second clip, explicitly flagging that it was game dialogue rather than a verified streamer reaction.
- That keeper run exposed the Windows UTF-8 transport bug during preview; the fix has a regression test. The original failed invocation remains counted in the diagnostic record. A later full run returned a valid rejection without manual candidate/title/edit selection.
- A preview-only recovery used the keeper run's third and last invocation after the UTF-8 fix. It requested a revision and flagged redundant captions and missing original cited frames. No extra invocation or automatic rerender was launched. Preview preparation now prioritizes cited source frames within its six-source/six-output budget, with a regression test. The clip remains unapproved.
- A separately labeled preview diagnostic rendered the historical interval and received a real preview rejection. It is not an autonomously approved clip.

Different development runs on the same recording are not a controlled editorial-quality benchmark. Do not treat this footage as a labeled positive case or claim these checks prove highlight quality.

## Remaining acceptance work

- Independently labeled worthwhile and ordinary/ambiguous source cases, including a full positive selection-to-preview path and owner viewing of the complete result.
- Automatic webcam-region estimation and validated react rendering are now implemented, alongside blur/fill. Ambiguous evidence falls back to blur; continuous tracking and broad quality coverage are not claimed. See [framing](../framing.md).
- Comprehensive runtime tool/unrelated-file/network restriction tests, process-tree failure testing and a dedicated authenticated runtime policy.
- Larger recordings, durable retry accounting, quota/account admission state, storage budgets and recovery in later milestones.

The offline backend path now runs without this chat issuing each stage command. P2 acceptance is still tracked separately from implemented code and passing technical tests.

## Current evaluation and recovery tooling

Use [the evaluation guide](../evaluation-guide.md) for reproducible manifests, existing-report analysis and explicit bounded new executions. Native encoding/inference recovery and source-preservation checks are documented [here](reviews/native-processing-recovery.md). Old tests/counts and scope statements above describe the original P2 increment.
