# Operational events

Named lines written by the backend and Night Studio. Grep the `clipfarm start` terminal, a stage `process.log`, or the browser console for the event name. The owner-facing toast stays a short sentence. This list is the reason behind it.

A line looks like `18:04:01 WARNING scan.chunk.unavailable scan=... start_ms=0 end_ms=300000 reason="..."`. In a terminal, warnings are yellow and errors are red, so they stand out from Uvicorn's green request lines. Fields with spaces are quoted. Signed URL queries and credential values are removed before the line is written. `CLIPFARM_LOG_LEVEL` defaults to `INFO`, so `debug` lines stay hidden until raised. Restart `clipfarm start` after a logging change.

Night Studio prefixes the same names with `[Night Studio]` in the browser console. The dev-server terminal still prints proxied HTTP statuses separately.

## Backend

| Event | Severity | Owner sees | When |
|---|---|---|---|
| `scan.recording.unavailable` | warning | The scan ends failed or partial | The recording URL could not be resolved |
| `scan.avatar.skipped` | info | Nothing extra | Channel art could not be fetched; the scan continues |
| `scan.lease.lost` | warning | The scan stops moving | Another scanner took the scan, or the lease expired |
| `scan.recording.refresh_failed` | warning | A gap on the recording | A chunk retry could not refresh an expired media URL |
| `scan.chunk.unavailable` | warning | A gap on the recording | Audio for that span could not be read |
| `scan.chat.unavailable` | warning | Chat stays absent from ranking | The public chat replay could not be downloaded |
| `scan.stopped` | warning | The scan ends partial or failed | Time limit or repeated media failures ended it early |
| `scan.finished` | info, or warning when partial or failed | The scan status | Ranking finished |
| `scan.pick.rejected` | warning | The moment shows as not queued | A picked moment could not be submitted |
| `scan.pick.waiting` | info | The moment stays waiting | The queue had no room for a picked moment |
| `job.editorial_disabled` | info | The clip job shows blocked | Select or assess ran while the AI editor is off |
| `job.lease.lost` | warning | The stage stops | The worker lost the job lease |
| `job.stage.timeout` | warning | The clip job shows blocked | The stage passed its deadline |
| `job.stage.crashed` | error | The clip job shows blocked | The stage process exited on its own. `note` is the end of `process.log` |
| `job.stage.failed` | warning | The clip job shows the failed or blocked state | The stage caught an error. The reason includes the underlying cause when there is one. The stage process also writes this into `process.log`; the worker repeats it in the `clipfarm` terminal |
| `job.as_picked.unavailable` | warning | The clip waits for the editor | The editor is off, but the picked window had no sampled frames to render from |
| `secrets.saved` | info | The credentials show as saved | A credential group passed its check and was stored. Field names are logged, never values |
| `secrets.refused` | warning | The reason, such as "Twitch refused this client ID and secret." | A credential check failed; nothing was stored |
| `secrets.deleted` | info | The credentials show as not set | A credential group was removed |
| `secrets.environment_ignored` | warning | Nothing | Old Twitch variables are still set in the environment. Run `clipfarm secrets import-env`, then remove them |
| `twitch.credentials_unavailable` | warning | Twitch channels show unknown | This machine cannot read the secret store (no or a different master key) |
| `twitch.token_refreshed` | info | Nothing | The backend obtained a new Twitch app token |
| `twitch.token_refresh_failed` | warning | Twitch channels show unknown | Twitch refused the stored client ID and secret, or could not be reached |
| `editorial.api_key_unavailable` | warning | The clip job waits for sign-in | An API editor could not read its key from the credential store on this machine |
| `api.not_found` | info | "Not found." | A command named something that is gone |
| `api.rejected` | warning | "The backend refused this in its current state." plus the short reason when it is safe to show | A command did not fit the current state |
| `api.invalid` | warning | "The backend rejected some of the input." | The request body or query failed validation. Field names are logged, not the submitted values |
| `api.failed` | error | "The backend hit an error." | An unexpected exception. The traceback follows this line |
| `layout.preview.failed` | warning | "The preview could not be rendered." | The layout still could not be drawn |
| `layout.frame.failed` | warning | "The frame could not be read." | A source frame could not be extracted |
| `editorial.profile.rejected` | warning | "ClipFarm's dedicated credential folder is invalid." | The dedicated Codex or Claude folder could not be used |
| `editorial.account.unavailable` | warning | The account card shows the status code | A signed-in check failed for a reason other than the CLI being missing |
| `editorial.events.unreadable` | warning | The job failure may lack the provider's own reason | The editorial event file could not be read |
| `process.heartbeat.failed` | warning | The scanner or worker looks offline | A heartbeat could not reach the database. The next successful beat marks it online |
| `process.child.started` | info | The `clipfarm start` terminal | A supervised scanner or worker started |
| `process.child.stopped` | info | The terminal | That child stopped because ClipFarm was interrupted |
| `process.child.exited` | warning | The terminal, then an automatic restart | A supervised child exited on its own |
| `process.contain.failed` | warning | The terminal | The child could not be tied to the `clipfarm start` process |
| `live.watch.unavailable` | warning | The watch shows an unknown state | A channel check failed |
| `live.media.unresolved` | warning | The session retries | A live recording URL could not be resolved |
| `live.transport.failed` | warning | The session reconnects | The recorder transport closed |
| `live.recorder.stop_dropped` | warning | Nothing extra | Stopping the recorder dropped trailing segments |
| `live.candidate.missed` | info | The candidate is missed | The source window was gone or expired |
| `live.candidate.waiting` | info | The candidate waits | Queue or storage pressure deferred it |
| `live.candidate.unprepared` | warning | The candidate is missed | The source file could not be prepared |
| `live.audio.unavailable` | warning | That segment produces no moment | Audio energy for a live segment could not be read |
| `live.candidates.blocked` | warning | The session shows candidate processing blocked | A live tick could not finish detection or materializing |
| `capture.recorder.failed` | warning | The live session retries | FFmpeg could not start. The live session line names the session; this line keeps the system error |
| `capture.materialize.failed` | warning | The candidate is missed | A live window could not be cut into a source file |
| `provider.replay.failed` | warning | Chat stays absent from ranking | The chat replay downloader could not be started. `scan.chat.unavailable` follows for the scan |
| `storage.reclaim.deferred` | warning | Cleanup reports the file as deferred | An artifact file was still busy or could not be deleted |

Quiet on purpose: a malformed chat line, a health check, a missing editorial CLI (the account card already says so), and validation that becomes `api.invalid`. Those are expected. The events above are the failures that used to leave only a status word.

## Night Studio

| Event | Severity | Owner sees | When |
|---|---|---|---|
| `ui.request.failed` | warning | A toast, unless that screen already explains the failure or the backend is already known to be down | A query or command failed. The same line repeats at most once a minute |
| `ui.change_stream.down` | warning | The activity stream shows as delayed | The change stream dropped. Logged once per outage |
| `ui.library.fallback` | warning | The recordings list still loads | This Night Studio is newer than the running API's library route. Logged once per page load |
| `ui.player.closed` | debug | Nothing | A moment click replaced the YouTube player while its previous request was still open. This is expected, and it does not raise the "Something went wrong" toast |
