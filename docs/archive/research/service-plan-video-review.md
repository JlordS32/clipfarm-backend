# Video workflow comparison with the Clip Factory service plan

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../../README.md) for current instructions.


Reviewed 20 November 2026 against an earlier service-plan draft.

Research reference: this report describes the separate upstream checkout and earlier architecture discussion. Recommendations remain proposals. The [current service plan](../service-plan.md) and [implementation draft](../implementation-plan.md) are under review. The newer implementation sequence starts locally and defers hosting and paid-provider comparisons; the historical recommendations below are not execution instructions.

## Finding

Keep the planned hosted coordinator, durable queue, recorder separation, review revisions and recovery design. Change the implementation sequence to test an external processing service before investing deeply in our own processing pipeline. Submagic is a candidate processing/publishing adapter; it is not evidence that our unattended live service already exists.

The main opportunity is reducing development work on editing and later publishing. The main unresolved product risk remains identifying worthwhile GTA VI moments with correct framing, context and captions.

At the time of the research, the separate upstream checkout contained a planning document, working CLI scripts and one sample export. ClipFarm currently contains documentation and repository configuration only. This review compares proposed execution with demonstrations and documentation, not two deployed services.

## Material reviewed and evidence limits

- [Supplied video: Damian Malliaros, 19:10, 11 June 2026](https://www.youtube.com/watch?v=lge0jth5sl0). Reviewed its full automatic transcript and sampled demonstration frames, including a higher-resolution publishing frame. Automatic captions sometimes misrecognize names.
- [Related video: Vince Opra, 5:58, 24 July 2026](https://www.youtube.com/watch?v=MuWIvIsdStw). Reviewed its full automatic transcript and sampled frames. It demonstrates MCP-driven generation and downloadable results; recurring operation is proposed. [Generation segment](https://www.youtube.com/watch?v=MuWIvIsdStw&t=195s), [recurring-work suggestion](https://www.youtube.com/watch?v=MuWIvIsdStw&t=252s).
- Current Submagic API, MCP, publishing, limits and pricing documentation, linked beside the relevant findings below.
- Current Content Rewards creator terms for campaign workflow implications.

Both video descriptions include affiliate/referral links. Their demonstrations are useful workflow evidence, but are not independent quality, reliability or profitability benchmarks. No paid Submagic processing, account connection, publication or campaign submission was performed for this review.

The supplied video's key evidence locations are [recorded-source clipping at 03:03](https://www.youtube.com/watch?v=lge0jth5sl0&t=183s), [MCP setup at 06:31](https://www.youtube.com/watch?v=lge0jth5sl0&t=391s), [prompt-triggered workflow at 09:38](https://www.youtube.com/watch?v=lge0jth5sl0&t=578s), [optional watcher at 10:55](https://www.youtube.com/watch?v=lge0jth5sl0&t=655s), [scheduling at 12:39](https://www.youtube.com/watch?v=lge0jth5sl0&t=759s), and [test publication at 17:00](https://www.youtube.com/watch?v=lge0jth5sl0&t=1020s). The on-screen test shows a clip on social profiles. It does not establish prolonged unattended operation or revenue.

## Comparison against the existing plan

| Area | Existing plan | Assessment and recommended action |
|---|---|---|
| Starting point | Build service foundation around our saved sample | Add a bounded processing comparison before committing to a large custom editing implementation |
| Live Twitch capture | Dedicated recorder, chat listener, rolling buffer, persistent candidates | Keep. Recorded-source processing is a separate capability; validate real live ingest on the chosen host early |
| Moment selection | Chat/audio first; semantic analysis later | Move an editorial evaluation set into the first milestone. Technical export success is insufficient |
| Transcription and styling | Local Whisper, ASS captions and FFmpeg | Preserve the native implementation as a baseline; evaluate Submagic behind one processing boundary |
| GTA VI presentation | Webcam above gameplay, crop confidence and blur fallback | Keep. Test providers on dual-region gameplay framing instead of assuming generic face tracking preserves the game action |
| Scheduling and publishing | Deferred until production works | Sensible scope. Evaluate an external publishing provider before building separate platform integrations |
| Recovery and scaling | Leases, idempotency, process isolation, persistent state and additional nodes | Keep. Add external-job reconciliation if processing is outsourced |
| Economics | Benchmark hosting; retain campaign/rate metadata | Add cost per approved clip, provider budgets and explicit credit accounting |
| Campaign operation | Rule/version references and future publishing ledger | Add deadline-aware campaign submission state when publishing is implemented |
| Operator control | API now, frontend later | Keep. Expose provider state, spend and review evidence through the same API |

## 1. Submagic can replace part of the processing implementation

The documented API accepts a YouTube source for Magic Clips, or an uploaded video through a separate endpoint. It supports caption templates, length controls and face tracking; the result is asynchronous and includes project/clip identifiers. [Create Magic Clips](https://docs.submagic.co/api-reference/magic-clips), [upload endpoint](https://docs.submagic.co/api-reference/magic-clips-upload).

Recommendation: introduce a small `ClipProcessor` boundary with native and external implementations. Let the service select an implementation per job/policy. Keep session identity, candidate provenance, artifact retention and owner approval in our database regardless of who renders the clip.

Treat these as distinct operations:

- Discovering candidate windows from a longer recording.
- Rendering a moment whose boundaries we have already chosen.

Sending a precisely selected reaction to a long-to-short selector could alter the boundaries again. The adapter must declare which operations it supports. A caption-only provider operation should preserve our selected source interval unless its edit policy explicitly says otherwise.

For GTA footage, default stock B-roll and aggressive silence removal off. They can obscure the action or remove a pause needed for a joke or reaction. This is an editorial recommendation to test, not a measured defect in Submagic.

## 2. The hosted service still owns continuous operation

Use REST from a deterministic worker for stable production operations. MCP remains a useful interactive administration surface. Our coordinator must still watch channel eligibility, start/stop capture, refresh source URLs, manage disk pressure and recover after a host/process failure.

Current MCP setup supports account sign-in, with an API-key alternative. Its documentation warns that another create call starts another job. Configure secrets through server configuration rather than copying them into prompts. [Current MCP setup and execution behavior](https://docs.submagic.co/mcp-server).

The original queue contract assumes local processing. External processing needs an additional durable record containing provider, operation, source digest, provider project ID, submission state, last check, completion deadline, budget reservation and retrieved artifact IDs.

Recommended external-job lifecycle:

```text
prepared -> submitting -> processing_external -> retrieving -> validating -> ready_for_review
                     \-> submission_uncertain -> reconciling
```

Release the ordinary worker slot after successful external submission; a short-lived reconciliation task polls later. Do not hold a database transaction or a CPU slot while a remote project renders.

Use completion callbacks plus bounded status reconciliation. Authenticate callbacks using supported provider mechanisms; if callback authenticity cannot be established, use them only as hints and fetch authoritative project state. Deduplicate completion events and download final assets into our own store. [Project state retrieval](https://docs.submagic.co/api-reference/get-project).

If a create request times out after the provider accepted it, move to `submission_uncertain`. Search/reconcile existing provider projects using the recorded correlation information before retrying. If the provider cannot disambiguate it, require operator resolution. Automatic resubmission could charge twice even when our local queue is idempotent.

## 3. Source handling and costs change the batching decision

The upload documentation currently lists a 120-minute/10-GB limit. The pricing page separately lists three-hour Magic Clips sources. Those are different published surfaces; account/endpoint behavior needs testing. Do not assume an arbitrary multi-hour Twitch broadcast can be submitted as one job. [Upload limits](https://docs.submagic.co/api-reference/magic-clips-upload), [pricing comparison](https://www.submagic.co/pricing).

For live work, keep our own capture and materialize bounded input windows. For archive work, support chunked imports with source offsets and deduplication across overlapping boundaries. Candidate windows and archive chunks should have different processing policies.

Magic Clips API jobs currently consume eight account credits per project, distinct from the API-minute packs. A project can produce multiple clips. [Credit model](https://docs.submagic.co/api-reference/magic-clips).

Illustrative arithmetic: twenty separately submitted source projects per day would consume 160 account credits per day, or 4,800 over thirty days, at that documented rate. Twenty output clips do not imply twenty source projects. The current Business pricing page lists 300 monthly credits. This makes indiscriminate per-trigger submissions a potentially poor fit; measure batching and accepted output before choosing a subscription. These figures are not a quote for our workload. [Plan allowances](https://www.submagic.co/pricing).

The rate-limit page also contains different headline and endpoint-table allowances. Read actual response headers, handle `429`/retry delays, and confirm limits for the chosen operation/account. [Rate-limit documentation](https://docs.submagic.co/rate-limits).

Track compute/provider cost, retries and reviewer time per approved clip, rather than optimizing only the number of generated clips.

## 4. Clip quality needs an earlier acceptance gate

Our earlier 90-second sample proved the file pipeline works. It did not establish that the selected scene was a strong highlight. The next test should use representative recordings with a manually labeled set of worthwhile moments.

Proposed evaluation:

1. Use three permitted, approximately twenty-minute sources: ordinary gameplay, a reaction-heavy segment, and a mixed segment with menus/cutscenes and changing webcam placement.
2. Label promising moments and acceptable boundaries before looking at provider rankings.
3. Process the same sources through the native baseline and, once access/budget is arranged, Submagic.
4. Compare useful-clip yield, missed labeled moments, setup/payoff completeness, caption errors, game/face framing, time to review and cost per approved clip.
5. Record reviewer reasons and inspect failures. Decide whether to use native processing, external processing, or external rendering for selected moments only.

Vendor virality scores are ranking signals. There is no demonstrated calibration from those scores to our GTA VI views or revenue. Store them separately from observed engagement; do not treat a score as a probability or bypass review based on it. The documented response breaks the score into several components, which can be stored as provider evidence. [Score/result fields](https://docs.submagic.co/api-reference/magic-clips-upload).

## 5. Publishing can also use a provider, with qualifications

Submagic documents publishing and future scheduling for exported projects to connected accounts, with platform-specific post metadata. It requires an exported project and connected social accounts; plan restrictions can apply. [Publishing API](https://docs.submagic.co/api-reference/publish-project).

We should investigate a `Publisher` adapter before implementing individual social APIs. There is an important unresolved compatibility test: can a video rendered entirely by our native pipeline be published through this route without another editing charge or unwanted transformation? The documented endpoint takes a Submagic project ID, so arbitrary native MP4 support should not be assumed.

Even with a provider, retain per-platform publication status, post URL, scheduled time, retry/reconciliation state and approval revision. A successful scheduling response is different from a verified live post. One failed platform must not cause successful platforms to be posted again.

Posting volume should be a configurable per-account policy based on results and current platform rules. The video's suggested ramp is not evidence of a universal safe posting rate or an algorithmic guarantee.

## 6. Campaign execution needs a separate completion step

Current Content Rewards terms require submission within thirty minutes after publishing and describe campaign review and payout conditions. A successful social post is not a completed paid campaign workflow. [Creator terms, sections 7-8](https://contentrewards.com/terms).

When publishing is added, persist the actual published timestamp and campaign submission deadline, reserve time for retries, and expose an alert/action if submission is incomplete. Confirm whether a supported campaign integration exists; do not invent an API or assume browser submission can be unattended. Keep estimated campaign earnings separate from approved and settled payments.

The supplied video's earning examples should not become our business assumptions. We have not verified an active campaign for the sampled creator or established an agreement with them.

## Recommended execution order

| Priority | Change | Result needed before advancing |
|---|---|---|
| P0 | Add a processing comparison and editorial evaluation set before the original milestone 1 grows | Decide the processing boundary using the same source inputs and an explicit budget |
| P0 | Move hosted Twitch media/chat feasibility ahead of the full API build | Prove the chosen host can capture and reconnect to a real permitted stream |
| P1 | Build the minimum durable coordinator, queue and API around the selected processor | One configured live stream reaches reviewable output without an active chat session |
| P1 | Add external submission reconciliation and cost caps if outsourcing | A timeout, duplicate callback or worker restart does not blindly create another paid job |
| P1 | Keep crop/content review separate from technical validation | Playable files can still be rejected for poor framing, missing context or weak moments |
| P2 | Keep the existing soak, fault injection and multi-host scale-out gates | Evidence of bounded storage, recovery and configurable node capacity |
| P2 | Evaluate provider publishing when production is stable | Approved revision becomes a verified post with campaign submission accounted for |

The first deployment still runs one stream. Retain configurable capacity and the planned ability to add recorder/worker nodes; no hard three-stream cap is introduced.

## Recommendation

Build a small service that owns source capture, state, budgets, review and recovery. Compare native and managed processing before expanding custom editing work. Use a provider wherever it wins on measured quality, cost and integration effort, while preserving our source provenance and exported artifacts.

This review adds recommendations in a separate document. The original service plan and runtime scripts have not been rewritten. The next concrete task is the bounded processing/host-feasibility evaluation, with any paid provider access arranged before paid calls are made.
