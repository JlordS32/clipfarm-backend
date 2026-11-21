# Editorial evaluation rubric and case index

Updated 21 November 2026. This is an initial rubric, not a completed quality benchmark. Owner thresholds and independent labels remain pending P2 acceptance.

Review each complete source window before looking at detector scores or the agent's answer. Record an expected disposition and approximate interval with a reason. Keep held-out cases separate from cases used to tune thresholds or prompts.

| Criterion | Review question |
|---|---|
| Event value | Is there a distinct reaction, joke, surprise, skillful event or meaningful payoff? |
| Context | Does the clip include enough setup and finish after the payoff? |
| Grounding | Are the title, caption and claimed reaction supported by actual footage? |
| Framing | Are gameplay, webcam and important scene changes visible? |
| Captions and audio | Are words timed/readable, speech coherent and audio usable? |
| Uncertainty | Does missing context or sparse evidence warrant needs_review? |

Proposed acceptance: a worthwhile labeled case reaches a technically valid, reviewable clip without manual candidate/title/layout selection; an ordinary case is allowed to reject; unsupported claims never count as a pass. The owner must view the complete positive output before acceptance. Sampled preview approval alone is insufficient. A quiet worthwhile case omitted by detection is a recorded recall miss, even if the editorial agent would accept it when manually supplied.

| Case | Current evidence | Acceptance status |
|---|---|---|
| Ordinary dialogue/travel, existing 90-second sample | Real selection rejects; diagnostic preview rejects weak value and captions | Useful negative diagnostic; not independently labeled/held out |
| Clear streamer reaction or worthwhile event | Source and independent label needed | Pending |
| Quieter GTA RP possibility,100s edited upload | Independent assistant pre-label needs_review; autonomous selection/render/preview accepted37.567s | Owner watched and gave positive initial feedback on 21 November; not held-out ground truth |
| Gameplay/webcam or scene change | Source and independent label needed | Representative quality coverage pending; automatic static framing/react layout is now implemented |
| Ambiguous ordinary gameplay | Independent source and label needed | Pending |

For every new case, record source provenance/digest, source-relative bounds, label/reviewer reason, detector proposals and misses, selected edit, exact rendered revision, whole-video review and configuration versions. Do not infer ground truth from activity scores, an upstream title or an agent's self-assessment. P2 currently accepts bounded source windows of at most 120 seconds; longer evaluation material must be split with known source offsets.

The new functional output and its exact local paths are recorded in [the acceptance ledger](../reviews/acceptance-gates.md). Automatic static webcam-region estimation/react layout is implemented; representative held-out coverage remains incomplete.

Owner review on 21 November 2026: the generated clip was watched and "looks good so far." This supports the initial prototype result; it does not establish publication permission, representative precision/recall or final quality thresholds. Exact reviewed clip digest: 1920c1ab95cffc4af2000447414000c84682950d93666dfa8765059e8f17d892. The original execution report remains unchanged; this is a later review record.
