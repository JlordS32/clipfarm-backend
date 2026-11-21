# Follow-up checklist

Updated 21 November 2026 (Australia/Sydney). Originally saved for revisiting on Saturday 21 November.

## Owner actions

- [x] Watched the generated 37.567-second clip. Owner feedback on 21 November 2026: "looks good so far." Recorded as positive prototype feedback, not publishing authorization. Exact output: var/evaluation/speed-gta-rp/runs/3b2c4865-7cea-4b81-b580-f22f4d809fca/revision-0/clip.mp4.
- [x] Registered the Twitch application and configured client ID/secret in ignored .env.
- [x] Completed bounded authenticated Twitch preflight: matching client/token, live/offline/category metadata, unknown user and invalid-token 401 behavior. An app token was saved locally without displaying it.
- [ ] Refine [the editorial rubric](evaluation/editorial-rubric.md) as more examples are reviewed. No additional owner action is required immediately.
- [ ] Configure the initial approved channel/watchlist for actual ongoing use; public YouTube remains the selected development path.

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

- [x] Owner viewed the initial clip and gave positive prototype feedback.
- [ ] Final quality thresholds and broader per-case acceptance remain iterative work.
- [ ] Broader independently labeled and held-out footage, including a clear strong reaction, quieter worthwhile events, and scene/webcam changes. The current sample is promising developmental evidence, not a completed benchmark.
- [x] Implemented source-bound automatic webcam-region estimation and native react layout, with blur fallback for ambiguous evidence. Static sampling is not continuous webcam tracking. See [framing](framing.md).
- [x] Proved actual FFmpeg encoding and cached Whisper/CTranslate2 inference interruption, cleanup, source preservation, fencing and successful restart. Recorded bounded resource observations. See [the native recovery report](reviews/native-processing-recovery.md).
- [x] Added configurable shared preparation/render/media concurrency caps with native PostgreSQL tests, including capacity above three.
- [x] Added [reproducible evaluation](evaluation-guide.md): analysis by default, explicit bounded execution, persistent source budgets and no quality scores from non-independent labels.
- [ ] Complete P7 long-duration resource/fault/restore evidence after live capture and supervision exist.

P5 local observation/capture is implemented; see [its setup guide](p5-live-service.md). The owner deferred P6 Discord and P7 unattended pilots and will delegate the frontend separately. Publishing and deployment remain later work. Development uses public YouTube sources through provider boundaries; Twitch is an additional adapter. Unattended editorial remains disabled by default.

The current saved-source engineering completion record is [here](reviews/engineering-completion.md). Broader labels and future milestones remain separate from completed code.
