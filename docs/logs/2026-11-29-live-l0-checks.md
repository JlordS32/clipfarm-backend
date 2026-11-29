# Live clipping L0 checks, 29-30 November 2026

Phase L0 of the [live clipping plan](../live-clipping-plan.md): the P5 live processes on one real live stream, plus the open questions about chat, viewers and replay timing. Run on the owner's Windows laptop against an isolated database and work folder, with the AI editor off, so no model calls were made and nothing touched the owner's data.

## Recording run

- **Stream:** YouTube `@lofigirl` (a 24/7 music stream), 23:39 to 00:41 local time, about 61 minutes.
- **Processes:** `clipfarm-live observer`, `coordinator`, `recorder` and `moments`, each run separately as in [live setup](../live-service.md).
- **Result:** one session recorded the whole hour at epoch 0, so no reconnects. Its reason stayed `recording_chat_unavailable`. The observer saw the stream live on every check.
- **Moments:** analysis kept pace with capture to the end (`processed_end_ms` equal to the latest segment, 3,675,000 ms). It proposed no moments and queued no clips. 245 fifteen-second analysis pins were taken and released as normal. A steady music stream has no audio rises, so this run measures load and stability, not detection.

| Measure | Value |
|---|---|
| Python CPU (8 processes: 4 venv launchers and 4 interpreters) | 65.7 CPU-seconds in 54 minutes, about 2% of one core |
| ffmpeg CPU (the recorder's one capture process) | 53.8 CPU-seconds in 54 minutes, about 1.7% of one core |
| Python memory, all 8 processes | 152-299 MB; falling, not growing, over the hour |
| ffmpeg memory | 40-62 MB |
| Machine CPU, whole laptop | average 11%, peak 37%, including the owner's other work |
| Free RAM | never below 8.6 GB |
| Capture rate | about 11 MB a minute (1.5 Mbit/s at the default quality) |
| Capture on disk | flat at 105-108 MB once the rolling buffer filled: 41 segments of 15 s, about 10 minutes |
| Errors | none in any process log during the hour |

One crash came after the hour, from the test itself. The script's final `status` call started a fresh process, which applied migrations 037 and 038 (committed during the run) while the old observer was still running. The observer's cached query then failed with `cached plan must not change result type`. Lesson for L7: a new version's migration can stop processes still running the old one. Under `clipfarm start` the supervisor restarts them on the new code, but upgrades should still restart the whole service rather than mix versions.

## Signal checks

| Question | Answer |
|---|---|
| Anonymous Twitch chat | Works without a sign-in over IRC as an anonymous read-only user: 17 messages from `xqc` and 6 from `summit1g` in 45 seconds |
| YouTube live chat through yt-dlp | Works: 79 messages, the newest about 20 seconds old when read. Following it for hours remains unchecked |
| Viewer counts | YouTube gives `concurrent_view_count` through yt-dlp (3,834 on Lofi Girl); Twitch Helix gives `viewer_count`. Both now reach rules (L2) |
| Stream start time | YouTube `release_timestamp` is present while live and on the replay of a `was_live` video, so a live clip can be placed on the replay afterwards |

## Still open

- **Moment finding on a real streamer:** proposals per hour, and the load while moments are cut and queued. Needs a second run on a talking or gaming streamer.
- **Twitch recording:** only Twitch chat and metadata were checked.
- **Hours-long live chat:** whether yt-dlp keeps up with YouTube chat over hours, and how far behind it runs.
- **Viewer clips:** whether Twitch's Get Clips list helps rank moments.
- **Endurance:** the 24- and 72-hour pilots stay in L7.
