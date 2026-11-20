# Upstream project and earlier work

## Source project

- Repository: [Bodila51/gtavi-claudecode](https://github.com/Bodila51/gtavi-claudecode).
- Source revision reviewed: `dd95d393c6f74fe2ac14b0239f8826691e5dcb0e`.
- License: [upstream MIT license](https://github.com/Bodila51/gtavi-claudecode/blob/dd95d393c6f74fe2ac14b0239f8826691e5dcb0e/LICENSE).

ClipFarm is a separate project. The P2 heuristic detector adapts upstream scoring concepts/logic, with attribution retained in [the MIT notice](../../licenses/gtavi-claudecode-MIT.txt). Required media functionality is packaged locally rather than importing from the separate checkout. This reference does not select a license for ClipFarm's new code.

## What the earlier sample established

In the separate upstream checkout, a 90-second sample of an IShowSpeed stream was captured. Its scripts produced a timestamped transcript, three candidate intervals and a finished vertical clip.

The selected candidate used source seconds 0.70-23.78. The title was `This job needs a special ride`. The export used the reaction layout, webcam detection, word captions and audio normalization.

The assistant selected the streamer and candidate, wrote the title, supplied edit settings, connected the script stages, preserved metadata and inspected preview frames. Transcription, heuristic scoring, crop detection, rendering and technical checks were script-driven. Chat data and replay heatmaps were not used in that sample.

This demonstrated the file-processing workflow. It did not validate unattended live operation, editorial quality, monetization eligibility or reposting permission. The source recordings and generated media have not been copied into ClipFarm.

The [workflow comparison](../workflows/clip-generation.md) records the saved artifact evidence, repeat commands, assistant interventions and proposed automated replacements. The [implementation draft](../implementation-plan.md) begins with a local end-to-end proof before adding durable jobs and live capture.

## Planning history

The current [service plan](../service-plan.md) was brought forward from the earlier planning workspace and marked as a draft under review. The [video comparison](../research/service-plan-video-review.md) is preserved as research, not an implementation mandate.
