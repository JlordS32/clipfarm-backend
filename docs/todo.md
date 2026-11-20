# Follow-up checklist

Updated 21 November 2026 (Australia/Sydney). Originally saved for revisiting on Saturday 21 November.

## Owner actions

- [ ] Watch the complete 37.567-second evaluation clip and record whether you would post it. Review context/payoff, caption accuracy/readability, audio and gameplay/webcam framing. Exact local output: var/evaluation/speed-gta-rp/runs/3b2c4865-7cea-4b81-b580-f22f4d809fca/revision-0/clip.mp4. Its report is alongside that revision directory. These ignored artifacts exist on this development machine, not in a fresh clone.
- [ ] Review [the editorial rubric](evaluation/editorial-rubric.md) and agree acceptance thresholds. The clip has model-preview acceptance and no owner approval.
- [ ] Optional Twitch expansion: register the backend application and configure credentials locally using [the preflight guide](p0-twitch-preflight.md). Keep secrets out of chat and Git. Twitch setup does not block the selected public YouTube development path.
- [ ] Tell the assistant when Twitch is configured so its authenticated provider checks can be run before enabling that adapter.

## Completed assistant follow-up

- [x] Verified anonymous YouTube metadata resolution for an uploaded video, a live IShowSpeed source, category metadata and unavailable sources. Successfully downloaded only a bounded 100-second evaluation window.
- [x] Ran an autonomous saved-source selection/render/preview path. The model chose sample 29.480-67.040 seconds and accepted its 37.567-second blur-layout output in two invocations, with no manual title, boundaries or edit settings.
- [x] Recorded an independent assistant pre-label before pipeline output. Ordinary-dialogue negative evidence remains available from P0. The new sample is an edited GTA RP upload, not verified GTA VI or held-out raw-stream evidence.
- [x] Added configurable detector/ranker selection, recorded-job resolution and downstream validation, with native substitution tests.
- [x] Extended real PostgreSQL retention, quota-degraded processing, cancellation, fencing and budget checks.
- [x] Verified hard-killed supervisor recovery and per-stage bootstrap containment, including Windows virtual-environment interpreter identity.
- [x] Fixed uncertain editorial failure classification, source URL redaction and actual sampled-frame timestamps.
- [x] Updated [the gate ledger](reviews/acceptance-gates.md) with evidence and remaining limits.

## Remaining acceptance and engineering work

- [ ] Owner whole-video review and final quality thresholds.
- [ ] Broader independently labeled and held-out footage, including a clear strong reaction, quieter worthwhile events, and scene/webcam changes. The current sample is promising developmental evidence, not a completed benchmark.
- [ ] Automatic reaction/webcam estimation and layout coverage. Current supported layouts remain blur/fill; do not claim automatic webcam tracking.
- [ ] Native Whisper/FFmpeg interruption at internal processing checkpoints and broader long-running fault/resource evidence. Current hard-kill tests use controlled sleeping stage fixtures; native media happy paths are verified separately.

P5 live observation/capture, P6 Discord, P7 unattended soak, frontend, publishing and deployment remain later phases. Development uses public YouTube sources through provider boundaries; Twitch is an additional adapter. Unattended editorial remains disabled by default.
