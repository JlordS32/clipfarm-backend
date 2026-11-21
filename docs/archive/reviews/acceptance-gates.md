# Acceptance gate ledger

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


Updated 21 November 2026 (Australia/Sydney). Functional implementation and evidence are distinct from owner quality acceptance or unattended readiness.

| Gate | Evidence now | Status / remaining work |
|---|---|---|
| P0 editorial capability enforcement | Pinned tool-free CLI, forged-tool rejection, real structured calls and native timeout checks | Local capability gate passed; trusted CLI is not a whole-process OS sandbox |
| P0 development source access | Anonymous public YouTube uploaded/live/category/unavailable metadata checks plus bounded media retrieval | Passed development feasibility; Twitch credentials and bounded authenticated API preflight also passed; adapter implementation remains future work |
| P1 source foundation | Native immutable import/provenance and subprocess CLI import from unrelated working directories with stable identity | Exercised; original sources retained |
| P2 autonomous output | Public 100s GTA RP source yields 37.567s native1080x1920 audio clip; real model selection+preview in 2 calls | Functional positive path demonstrated; owner watched and gave positive initial feedback on 21 November |
| P2 negative/quiet quality | P0 ordinary-dialogue rejection and independently pre-labeled quieter RP possibility | Limited developmental evidence; no held-out representative benchmark |
| P2 substitution | Named typed configuration, recorded component IDs and native downstream substitution tests | Passed local contract checks; no arbitrary dynamic imports |
| P2 evidence timing | Native non-grid, short-tail, single-frame, shifted-origin and VFR sampling checks | Actual decoded PTS stored separately from requested time |
| P2 framing | Blur/fill preserve or crop scene as explicitly configured | Static source-bound estimation and react rendering implemented/tested; ambiguous or changing evidence falls back to blur. General tracking/quality still requires broader evaluation |
| P3 durability/recovery | Real PG leases, stale/cancelled result fencing, hard-killed native supervisor and bootstrap admission tests | Actual encoding/inference checkpoint interruption and restart passed; long-duration checks remain P7 |
| P3 account safety | Unknown launched transport failures remain ambiguous; quota/auth states explicit; durable source budgets survive retry/reanalysis | Verified with native transport stand-ins and PG integration, no billing fallback; persistent evaluation reservations also preserve ambiguity |
| P3 resource admission | Shared live-lease media caps, independent account slot, cancellation/expiry release and configurable capacity 8 tested | Bounded local-service admission passed; multi-host node admission remains future work |
| P3 retention | Approved source/revision references survive cleanup; aged unapproved control expires | Passed native PG/storage check |
| P4 private review API | Wrong/duplicate bearer rejection, authenticated status during account waits, Range/registration and exact-revision controls, preserved source URLs | Local API checks passed; frontend/Discord not implemented |
| P5 live intake | Persisted observation/intent, fenced sessions, native separate-media rolling capture, gap/pin recovery and automatic queue intake implemented | [Bounded P5 evidence](p5-review.md); current YouTube proposals use audio, with chat explicitly unavailable |
| P6-P7 | Deferred by owner | Discord and unattended operational pilots remain later work; frontend belongs to a separate agent next |

## Evaluation artifact

Source: https://www.youtube.com/watch?v=iatsOnNoLiI, uploaded by SpeedUniverse, performer IShowSpeed. The first100 seconds were retrieved for local analysis. This is an edited GTA RP upload with source time jumps; original-broadcast offsets remain unknown. Do not label it GTA VI or infer publication/reuse permission from availability.

An independent assistant inspected transcript plus sampled frames before pipeline execution and labeled the source needs_review, with possible quieter comedy around 24.5-58.5 seconds and another carried/released sequence. That limited label is not human whole-video ground truth. The actual pipeline independently chose 29.480-67.040 seconds, wrote its title/caption, rendered and obtained preview acceptance without a replacement edit. The chosen interval overlaps first- and third-ranked proposals; scores did not directly dictate the edit.

Local report: output/evaluation/speed-gta-rp/runs/3b2c4865-7cea-4b81-b580-f22f4d809fca/report.json. Exact clip: revision-0/clip.mp4 beneath that run. Immutable clip digest: 1920c1ab95cffc4af2000447414000c84682950d93666dfa8765059e8f17d892. Outputs remain ignored local artifacts. No upload occurred. Subsequent owner review on 21 November was positive initial feedback; no publication authorization or formal API review mutation was requested.

## Follow-up review

Scoped agents independently reviewed component/sampling code and worker/editorial/API changes. They found and helped repair requested-versus-actual frame timing, completion-read ambiguity, Windows stage containment and provenance redaction. Native tests exposed the Windows venv redirector's separate interpreter process; stage launch now uses CPython's base interpreter with the venv launcher marker, a PID handshake and a readiness gate before adapters execute. The same native tests verify preserved venv resolution and cleanup after supervisor death and ordinary per-stage closure.

Full regression, lint and type results are recorded in [the follow-up review](acceptance-follow-up.md). Remaining owner actions are in [the checklist](../../todo.md). [The implementation plan](../implementation-plan.md) retains later milestone gates; passing these checks does not establish production 24/7 readiness.

## Twitch credential and API follow-up

On21 November 2026, owner-provided local credentials obtained an app token and passed client/token validation. Existing TwitchDev was offline; xqc and a separate bounded live-stream metadata probe were online with category metadata. A random missing login returned an empty users array and an invalid-token probe returned 401. The token was saved only to ignored .env; the sanitized report is output/evaluation/twitch-preflight/summary.json. No capture, chat connection, observer, watchlist assignment or deployment was started. YouTube remains the development source.

## Engineering completion follow-up

[Automatic framing](../../framing.md), [evaluation tooling](../../evaluation-guide.md), real native processing interruption tests and configurable resource admission are implemented. [The completion record](engineering-completion.md) distinguishes verified code from quality coverage and P5-P7 readiness. Existing owner-reviewed media and approval history were not overwritten.
