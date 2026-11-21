# Editorial evaluation rubric

Use independently labeled source footage to judge whether the pipeline finds and edits worthwhile moments. [The evaluation guide](../evaluation-guide.md) documents commands and budgets.

Label the whole bounded recording before inspecting model output. Record creator/source identity, expected keep/reject/review disposition, acceptable source-relative boundaries, reviewer and reason. Include positive reactions, quieter worthwhile events, ordinary gameplay, ambiguous moments and scene/webcam changes. Split held-out cases by broadcast/creator so overlapping footage does not leak across sets.

Assess setup/payoff completeness, title grounding, readable captions, understandable framing, valid audio/video and owner review effort. Record missed worthwhile moments as well as selected outputs. Activity scores, upstream titles and model self-assessment are not ground truth. Owner approval does not measure virality or publishing eligibility.

Keep technical validity, model preview outcome, owner review and independent quality labels separate. Reviews identify the exact artifact digest and database revision. Replacing an edit invalidates earlier approval. Static framing evidence does not prove continuous tracking or every unsampled scene is correct.

Quality agreement/coverage metrics require independent labels and verified source identity. Non-independent development examples remain descriptive. Numeric release thresholds remain to be agreed from representative reviewed cases; successful execution alone is not a passed quality gate.

Sources are bounded to 120 seconds. [The template manifest](template.manifest.json) starts new cases; [the development manifest](development.manifest.json) analyzes locally available historical reports with zero new-call budget. Its sources/reports are ignored local artifacts and are not included in a fresh clone. Historical sample details remain in [archive](../archive/README.md).
