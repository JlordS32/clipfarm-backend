# P0 feasibility record

20 November 2026. Status: started; editorial permission and quality gates remain open.

## Update during P2

Fresh CPU transcription, real schema-constrained selection/preview calls and a prompt-injection smoke test have now run. See [the P2 evidence](p2-offline-pipeline.md). Comprehensive tool/unrelated-file/network isolation, process-tree failure testing and representative labeled quality cases remain open. The earlier checklist below records the initial P0 unit and must not be read as the latest execution status.

## Plan review

The modular local-first sequence remains appropriate. P0/P1 development is now authorized; P2 and later work remain deferred. Capability discovery and a signed-in account are not proof of enforced editorial isolation. Keep the real selection/preview and negative permission tests as explicit open gates rather than declaring feasibility passed.

## Observed locally

| Check | Evidence |
|---|---|
| Python | 3.12.10 |
| Environment tool | uv 0.13.4 |
| Codex | CLI 0.154.0; `codex login status` reports ChatGPT authentication |
| CLI interface | Help exposes image attachments, output schema, JSON events, final-message output, ephemeral execution and ignoring user configuration |
| Media tools | FFmpeg and FFprobe 8.1 |
| Native render smoke | Existing sample transcoded to a two-second 1080x1920 MP4 with audio; FFprobe confirmed duration and streams |

No credentials were opened or exported. No model invocation was launched in this diagnostic unit. The tool-denial/read-isolation configuration and account-available model still need a dedicated verified runtime test. A read-only shell sandbox alone is not proof that discretionary commands or unrelated reads are disabled.

Smoke output is ignored under `var/`. It is a codec test, not an editorial clip or approval. The original sample remains a historical functional fixture, not a labeled high-quality highlight.

## Evaluation cases and rubric

For each case record worthwhile event, setup/payoff completeness, grounded title, framing, caption quality and uncertainty, with reviewer reasons. Do not assign a quality label from the heuristic score alone.

| Case | Availability | Purpose |
|---|---|---|
| Existing 90-second iShowSpeed sample | Available in separate upstream checkout | Reproduce provenance and ordinary-dialogue/high-keyword-score failure |
| Strong streamer reaction | Pending permitted source and independent label | Meaningful positive case |
| Quiet worthwhile event | Pending permitted source and independent label | Detector recall blind spot |
| Scene/webcam movement | Pending permitted source and independent label | Framing changes |
| Ordinary gameplay | Pending permitted source and independent label | Rejection baseline |

## Open gates

- Real bounded selection and preview calls with timing and observed usage.
- Supported model choice and enforced command/tool/unrelated-file restrictions, including negative tests.
- Fresh CPU transcription smoke; cached transcription and the historical CUDA fallback are not a new model execution test.
- Representative labeled recordings, held-out cases and owner quality thresholds.
- Bounded provider status/category/error checks before P5. No live observer was started.

Independent source-import work in P1 may proceed, as allowed by the plan. These open gates must be resolved before relying on unattended editorial execution.
