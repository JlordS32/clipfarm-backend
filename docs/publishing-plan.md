# Publishing plan: YouTube Shorts from Night Studio

Proposed 27 November 2026; phases 0-4 done for YouTube. Phase 5 (TikTok, Instagram and Facebook on the owner's own apps) implemented 29 November 2026 against stubbed endpoints; its real sign-ins and uploads need the owner. See [implementation record](#implementation-record).

## Goal

- The owner connects a YouTube channel once from Settings by signing in with Google. No API key is pasted per upload, and the owner never handles tokens.
- An approved clip revision can be published to that channel from the clip page or in bulk from the Gallery, with an editable title, description, tags and visibility. The upload is always the exact approved revision.
- Uploads run in the background, survive restarts without creating duplicate videos, and report their state (queued, uploading, processing, published, failed) in Night Studio.
- Every published video keeps the source creator and original stream link in its description.

## Where it starts

| Area            | Today                                                                                                                                       |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| Clips           | Rendered revisions in `clip_revisions`; owner review is bound to an exact revision ID and artifact digest                                 |
| Credentials     | Encrypted secret store with an allow-listed group per provider (`features/credentials`), write-only routes, provider checks before saving |
| Background work | Separate scanner and worker processes with leases and heartbeats, supervised by `clipfarm start`                                          |
| Night Studio    | Owner-session gateway with an allow-list of backend routes; clip review page, gallery with multi-select, Settings sections                  |
| Provenance      | Runs keep the source creator and original URL                                                                                               |

## Verified facts

From Google's documentation, 27 November 2026. No sign-in or upload was made.

- Uploading uses `videos.insert` and always needs the channel owner's OAuth 2.0 consent; an API key cannot upload. There is no separate Shorts API: a vertical video of 60 seconds or less uploaded normally is classified as a Short, which every ClipFarm clip already is.
- Uploads from unverified API projects created after 28 July 2020 are restricted to private viewing. Public uploads need the project to pass the YouTube API Services compliance audit. The audit belongs to the owner of the Google Cloud project, so one audit covers every user who signs in through that project.
- Default quota is 10,000 units a day per project. Google's current quota page lists uploads in a separate bucket at 1 unit with a cap of 100 uploads a day; older material says 1,600 units. Phase 0 confirms the figure on the project.
- `youtube.upload` is a sensitive scope: until Google verifies the OAuth app, other users see an "unverified app" warning and, while the app is in Testing, refresh tokens expire after 7 days.

Sources: [videos.insert](https://developers.google.com/youtube/v3/docs/videos/insert), [quota and compliance audits](https://developers.google.com/youtube/data/guides/quota_and_compliance_audits), [quota costs](https://developers.google.com/youtube/v3/determine_quota_cost).

## Design

### Feature boundary

A new `features/publishing` package owns connections, publications and the publisher contract. Other features import only its public API.

```text
Publisher (protocol)
  connect_url(state, verifier) -> URL          # start of the provider's sign-in
  complete(code, verifier) -> Connection        # exchange, plus the channel it signed in
  start_upload(connection, file, metadata) -> UploadSession
  resume(session) -> UploadProgress             # bytes the provider holds, or the finished video ID
  status(connection, video_id) -> VideoStatus   # privacy actually applied, processing state
  revoke(connection)
```

`YouTubePublisher` is the first implementation. It uses `httpx2` (the HTTP client the Anthropic and OpenAI SDKs already install, now a direct dependency) against the documented REST and resumable-upload protocols, not the Google client libraries, so the dependency surface stays small and every request is testable with a stub transport. TikTok or Instagram later add another `Publisher` without changing the queue or Night Studio.

### Connecting a channel

- **Two client modes (selected 27 November 2026).**
  - *ClipFarm project (default).* Users click Connect YouTube and sign in through the OAuth client of the Google Cloud project ClipFarm owns. Until that project passes YouTube's compliance audit, every upload is set private by YouTube, whatever visibility was asked for. The owner can switch it to public in YouTube Studio afterwards (observed 28 November 2026); ClipFarm does not change it through the API. The project's daily upload quota is shared by all users of this mode, and while the OAuth app is unverified it is limited to 100 users with Google's warning screen.
  - *Own Google project (advanced).* A power user creates a Google Cloud project with a Desktop OAuth client and pastes its client ID and secret in Settings → Keys, as the `youtube` secret group. The check asks Google's token endpoint to redeem a made-up code: Google judges the client first, so a real client fails only with `invalid_grant` and a wrong one with `invalid_client`. They get their own quota, and their uploads become public once their own project passes the audit; until then they are locked private too.
  - The client in use is resolved per channel, so one install can hold channels connected through either mode.
- **Flow.** Authorization code with PKCE and a single-use `state`, scopes `youtube.upload` (upload) and `youtube.readonly` (channel name, avatar and the privacy a video actually received). Night Studio starts the attempt, opens Google's page, and receives the redirect on its own loopback route (`/oauth/youtube/callback`), which forwards `code` and `state` to the backend. The backend exchanges them, reads the channel with `channels.list?mine=true` and stores the refresh token encrypted in the secret store as a managed value. Access tokens live only in memory.
- **Several channels.** Each Connect adds one channel (a Brand Account channel is chosen on Google's page), with its own encrypted refresh token, so one install can publish to many channels. Each channel has its own defaults (visibility, description template, tags) and an optional routing rule by streamer profile, so a clip proposes the right channel. Disconnect calls Google's revoke endpoint for that channel only, then deletes its stored token.
- **Shared limits.** Google's daily upload cap belongs to the Google Cloud project, so it is shared by every connected channel; ClipFarm counts it per project and also per channel for YouTube's own channel limits. While the OAuth app is in Testing, every connected Google account must be a listed test user and each sign-in expires after 7 days.
- **Duplicate protection across channels.** YouTube's spam and reused-content policies target channel networks posting the same clips. The same revision can go to one channel only by default; sending it to a second channel needs an explicit confirmation that names the risk.
- A refused or expired refresh token marks the channel `reconnect_required`; queued uploads wait and Night Studio shows a reconnect banner, the same way an editor sign-in wait does.

### Publications

A publication is one approved revision sent to one channel. Migration adds:

| Table                   | Holds                                                                                                                                                                                                                                                                        |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `publishing_channels` | Provider, channel ID, title, avatar URL, state (`connected`, `reconnect_required`, `disconnected`), per-channel defaults, optional streamer profile routing, connected and checked times                                                                               |
| `publications`        | Run, exact `revision_id` and artifact digest, channel, metadata JSON (title, description, tags, category, visibility, `selfDeclaredMadeForKids: false`), state, attempt and lease fields, idempotency key, provider video ID, applied visibility, error code, timestamps |

States: `queued` → `uploading` → `processing` → `published`, plus `failed`, `cancelled` and `unconfirmed`. Rules:

- Only an approved revision can be queued, and the publication is bound to that revision's digest: a later edit never changes what was published. Publishing the same revision to the same channel twice is refused unless the owner removes the first record; a second channel needs the confirmation above.
- A separate `clipfarm publisher` process claims publications with a lease and heartbeat, supervised by `clipfarm start` beside the scanner and worker. It never runs inside clip production, so an upload cannot delay rendering.
- **No duplicate videos.** The resumable session URL is saved (encrypted, it is a capability) before any byte is sent. After a crash the publisher asks the session how many bytes it holds and continues, or learns the finished video ID. If the session has expired and the outcome is unknown, the publication becomes `unconfirmed`: Night Studio asks the owner to check the channel and mark it published or retry, mirroring unresolved editor requests. ClipFarm never silently uploads a second copy.
- **Quota.** A per-channel daily count is kept against the configured cap (default 100). `quotaExceeded` or `uploadLimitExceeded` pauses that channel until the quota resets at midnight Pacific time and shows when uploads resume.
- **Visibility.** After processing, the publisher reads the video's applied privacy. A video requested as public that comes back private is recorded as `private_locked`, and Night Studio explains that public uploads need the Google project's audit.

### Metadata

- Title from the revision's title (at most 100 characters), description from a Settings template, tags from the clip and the streamer profile, category Gaming (20), visibility default `private` until the owner changes the default.
- The description always ends with an attribution line naming the source creator and original stream link, built from the run's provenance; the owner can edit the rest. `#Shorts` is optional in the template.
- Metadata is owner input to a third party: lengths and characters are validated before queueing, and nothing from transcripts or chat is ever placed in it unreviewed.

### API

All routes behind the owner token; no response contains a token, session URL or client secret.

| Route                                                           | Purpose                                                                        |
| --------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `GET /v1/publishing/channels`                                 | Connected channels and their state, quota used today and when it resets        |
| `POST /v1/publishing/youtube/connect`                         | Start a sign-in attempt; returns the Google URL                                |
| `POST /v1/publishing/youtube/callback`                        | Complete it with `code` and `state`                                        |
| `DELETE /v1/publishing/channels/{id}`                         | Revoke and disconnect                                                          |
| `GET /v1/clips/{run_id}/publications`                         | Publications of one clip with progress                                         |
| `POST /v1/publications`                                       | Queue approved revisions (one or many) with metadata; idempotency key required |
| `POST /v1/publications/{id}/retry`, `/cancel`, `/confirm` | Retry a failed upload, cancel a queued one, resolve an `unconfirmed` one     |

Dashboard events (`publication_queued`, `publication_published`, `publication_failed`, `channel_reconnect_required`) drive toasts and live updates.

### Night Studio

Built with the app-screen rules used elsewhere (one accent, quiet chrome, plain-language states), checked at desktop and phone width.

- **Settings → Publishing:** connect YouTube (repeatable), each connected channel as its avatar and name with its own defaults and streamer routing, uploads used today for the project and per channel, default visibility, description template with a live preview, and a plain note when uploads stay private because the Google project has not passed YouTube's audit.
- **Clip page:** a Publish panel on approved revisions: a channel picker (preselected by the streamer's routing), the editable metadata, the attribution line shown read-only, Publish, then a progress line (Queued, Uploading 42%, Processing on YouTube, Published with a link to the Short).
- **Gallery:** "Publish" in the multi-select bar for approved clips, sending each clip to its routed channel or one chosen channel, one metadata template per channel, and a small published mark on posters.
- **Banners and toasts:** reconnect needed, daily limit reached with the reset time, an upload that needs the owner to confirm it.

### Rights and responsibility

ClipFarm clips other people's streams. Publishing them is the owner's decision and responsibility: Night Studio says so once on connect, every description credits the creator and links the stream, and nothing is published without an approved revision and an explicit Publish action. Automatic publishing is a separate later switch, not part of the first phases.

### Security

- PKCE and single-use `state` with a 10-minute expiry; the callback rejects a mismatched state.
- Refresh tokens and upload session URLs are encrypted with the existing master key and never returned, logged or placed in a child process environment.
- Minimal scopes; the client secret is write-only like other keys; revoke on disconnect.
- The gateway allow-list adds only the routes above; its logs never record query strings of the callback.

## Phases

Each phase is its own verified commit, with API, schema and setup docs updated in the same unit.

| Phase           | Work                                                                                                                                                                                                                                                       | Acceptance                                                                                                                                  |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------- |
| 0. Gates        | Owner creates a Google Cloud project, enables the YouTube Data API, creates a Desktop OAuth client, adds the owner as a test user. Verify the loopback sign-in, `channels.list`, the upload quota figure and one private test upload with owner approval | A dated record in `docs/` of each answer                                                                                                  |
| 1. Connection   | `youtube` secret group, sign-in attempts with PKCE, callback, channel record, revoke, reconnect state                                                                                                                                                    | Stub-transport tests for exchange, refresh, refusal and revoke; one real sign-in with approval                                              |
| 2. Publications | Migration, queue, `clipfarm publisher` with leases, resumable upload with resume and `unconfirmed`, quota pause, applied-visibility check, events                                                                                                      | Tests with a stub transport for chunking, crash resume, expired session, quota and duplicate refusal; one private real upload with approval |
| 3. Night Studio | Settings section, clip Publish panel, gallery bulk publish, banners                                                                                                                                                                                        | Browser tests against fixture publishing routes; screenshots at 1440 and 390                                                                |
| 4. Later        | Scheduled publishing, auto-publish on approval behind a switch, other platforms                                                                                                                                                                            | Scheduling and auto-publish implemented 29 November 2026; other platforms in [phase 5](#phase-5-tiktok-instagram-and-facebook)              |

## Implementation record

27 November 2026, phases 1-3.

- Backend: `features/publishing` (contracts, `YouTubePublisher`, store, service, runner, routes), migration 031, `app/publishing.py` wiring, the `youtube` credential group, a `publisher` process under `clipfarm start` and `clipfarm publisher`. API, schema and setup docs updated.
- Night Studio: Settings → Publishing (connect, channels with defaults and streamer routing, daily uploads, the private-upload note), the loopback callback page, a Publish panel on approved clips, gallery bulk publish with a published mark, and banners for reconnects, the daily limit and unconfirmed uploads.
- Verification: 28 backend tests (stub transport for every Google request, PostgreSQL for queue rules, crash resume, expired sessions before and after the last bytes, failures after the last bytes, a missing file or video, quota pause, daily cap, reconnect, retry and cancel). Night Studio browser tests against fixture publishing routes.
- Not verified: any real request to Google. No account was signed in and nothing was uploaded.

Defaults chosen for the open questions below, until the owner decides otherwise: the description template is `{title}` without `#Shorts`; deleting a published clip in ClipFarm only removes it locally (the YouTube video stays up); the daily cap defaults to Google's 100.

### Phase 0, for the owner

1. Create the Google Cloud project, enable the YouTube Data API v3, configure the consent screen in Testing with both scopes, add your Google account as a test user and create a Desktop OAuth client ([steps](service-setup.md#publish-to-youtube)).
2. Put the client in `.env` as `CLIPFARM_YOUTUBE_CLIENT_ID` and `CLIPFARM_YOUTUBE_CLIENT_SECRET`, run `clipfarm migrate`, restart `clipfarm start`.
3. Connect your channel in Settings → Publishing, then publish one approved clip as private.
4. Record in `docs/` what happened: the sign-in, the channel read, the upload quota figure shown in the Cloud console, and the private upload's applied privacy.

### Phase 0 record

28 November 2026, by the owner, on a Desktop OAuth client of ClipFarm's Google project in Testing:

- Sign-in with PKCE and the loopback callback worked for two channels. A third Google account was refused with "This Google account has no YouTube channel": that account had no channel of its own.
- `channels.list?mine=true` returned the channel name and avatar.
- An approved clip uploaded, processed and published. Requested public, it came back private (`private_locked`), as expected before the audit. The owner then made it public by hand in YouTube Studio.
- The Cloud console shows 100 video uploads a day for the project, shared by every connected channel (both channels showed the same count). This matches the default upload bucket, separate from the 10,000 daily units.

Correction, 23 December 2026: Google's [revision history](https://developers.google.com/youtube/data/revision_history) says uploads from unaudited projects stopped being forced to private on 2 November 2026, before this upload. The audit therefore does not explain the private result, and a channel setting is a possible cause. Statements elsewhere in this plan that every unaudited upload arrives private are out of date.

Phase 0 is complete.

### Scaling decision

Selected 29 November 2026: until ClipFarm has users, publishing scales by **bringing your own Google project**, not by auditing ClipFarm's project.

- Each user who publishes creates their own Google Cloud project and Desktop OAuth client and saves it in Settings → Publishing → Your Google project. Their uploads spend their own 100-a-day quota.
- ClipFarm's own project (`CLIPFARM_YOUTUBE_CLIENT_ID`) stays for the owner and up to 100 test users.
- Uploads from any unaudited project arrive private; the user makes them public in YouTube Studio. A user's own project should be set to **In production** (no verification needed for their own use) so its sign-in does not expire every 7 days, as it does in Testing.
- Deferred until there are real users: the audit and quota extension below and OAuth verification of ClipFarm's project. TikTok, Instagram and Facebook follow the same bring-your-own model in [phase 5](#phase-5-tiktok-instagram-and-facebook).

### Before applying for the audit and quota extension

Deferred by the scaling decision above; kept here for when ClipFarm launches publicly.

Selected 28 November 2026; these are the remaining items before the ClipFarm project can serve many users:

- [x] Uploads carry exactly what the owner submitted; the credit line is pre-filled in the editable description instead of appended afterwards (YouTube Developer Policies III.C).
- [x] A disconnected channel's stored YouTube data (title, avatar, channel ID) is removed at once, along with the token (III.D.2).
- [ ] Public privacy policy and terms pages: name YouTube API Services, link Google's Privacy Policy and https://security.google.com/settings/security/permissions, link YouTube's Terms of Service, and give a contact. Owner task: needs a domain.
- [ ] OAuth app verification in Google Cloud (homepage, privacy policy, authorised domain), then publish the app out of Testing.
- [ ] Submit the Audit and Quota Extension Form with the expected upload volume, asking explicitly for more than 100 `videos.insert` calls a day.

### Phase 4 record

29 November 2026:

- **Scheduled publishing.** ClipFarm holds a queued upload until the chosen time rather than using YouTube's `publishAt`, which needs a public-capable (audited) project. The owner can move it or send it now while it waits.
- **Auto-publish on approval.** A per-channel switch, off by default. Clips approved after it is switched on, for streamers routed to the channel, are queued with the channel's suggested details. Nothing approved earlier, already sent or cancelled is touched.
- **Other platforms.** Planned in [phase 5](#phase-5-tiktok-instagram-and-facebook) as direct integrations on the bring-your-own model.

## Phase 5: TikTok, Instagram and Facebook

Selected 29 November 2026 by the owner: direct integrations on the bring-your-own model, so each user registers their own TikTok and Meta developer apps the way they bring their own Google project. An already-audited posting API is not used.

### Verified facts

From TikTok's and Meta's developer documentation, 29 November 2026. No sign-in or upload was made.

**TikTok (Content Posting API, Direct Post)**

- Sign-in: Login Kit for Desktop at `https://www.tiktok.com/v2/auth/authorize/` with `client_key`, comma-separated scopes and PKCE (required for desktop). Redirect URIs may only use `localhost` or `127.0.0.1`, must include a port (a wildcard port is allowed) and must be registered exactly.
- Tokens: the access token lasts 2 hours and the refresh token 180 days. Every refresh returns a new refresh token, which replaces the stored one.
- Posting needs `video.publish`. `creator_info/query` must be called first; the privacy level sent must be one of the options it returns.
- Upload: `post/publish/video/init/` with `FILE_UPLOAD`, `video_size`, `chunk_size` and `total_chunk_count`. Chunks are 5-64 MB (a file under 5 MB goes as one chunk; the last chunk may run to 128 MB). They are PUT in order to the returned `upload_url`, which lasts one hour. `post/publish/status/fetch/` reports `PUBLISH_COMPLETE` or `FAILED`.
- **Unaudited apps** post only as `SELF_ONLY` ("Only me"), to private accounts, for at most 5 users a day. Public posting needs TikTok's audit of the user's own app.

**Meta (Instagram and Facebook Pages)**

- One Meta app with Facebook Login covers both. Instagram's own login (no Facebook Page) can only publish from a public video URL, which a local ClipFarm does not have, so Instagram is reached through the professional account linked to a Facebook Page, where resumable upload works.
- Permissions: `pages_show_list`, `pages_read_engagement`, `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`, `business_management`. An app in Development mode works for its own admins and testers without App Review, which fits bring-your-own.
- A Page token obtained from a long-lived user token does not expire.
- **Facebook Reels**: `POST /{page-id}/video_reels` with `upload_phase=start` returns a `video_id`, the file goes to `rupload.facebook.com/video-upload/{version}/{video-id}` with `offset` and `file_size`, then `upload_phase=finish` with `video_state=PUBLISHED` and the description. Public only; 3-90 seconds; 30 API posts per Page per 24 hours.
- **Instagram Reels**: `POST /{ig-user-id}/media` with `media_type=REELS` and `upload_type=resumable` returns a container, the file goes to `rupload.facebook.com/ig-api-upload/{version}/{container-id}`, the container's `status_code` is polled until `FINISHED`, then `media_publish`. Public only; Meta's pages give both 50 and 100 API posts per account per 24 hours, so ClipFarm uses 50.
- Unconfirmed: whether `http://localhost` redirect URIs are accepted for a Development-mode app with "Enforce HTTPS" on. The setup guide tells the user to add the exact URI Night Studio shows, and to turn off Enforce HTTPS only if Meta refuses it.

### Design

- **Platforms behind the same boundary.** `Publisher` gains a provider name and label, a chunk plan (`chunk_length`), the access token on every upload call, a resume that can read progress with the token, and a processing check that can return the published post's own ID and public link. YouTube keeps its behaviour.
- **Sign-ins.** A sign-in is started for a provider (`youtube`, `tiktok` or `meta`) and returns to `/oauth/{provider}/callback`. A Meta sign-in connects every Facebook Page the user picks, plus each Instagram professional account linked to one, as separate channels (`facebook`, `instagram`). The channel stores its own long-lived token as its refresh secret.
- **Keys.** New credential groups `tiktok` (client key and secret) and `meta` (app ID and secret), checked with each platform's client-credentials grant before saving.
- **Quotas.** Daily caps per provider: YouTube's per-project cap as today, TikTok 15, Instagram 50 and Facebook 30 per account. A TikTok or Meta channel is its own quota key.
- **Metadata.** The same title, description and visibility. TikTok, Instagram and Facebook use the description as the caption (2,200 characters), ignore tags, and get a default template without `#Shorts`. Facebook and Instagram accept public only; TikTok offers "Only me", friends and everyone, limited by what `creator_info` allows.
- **Safety.** The rules that stop a second copy carry over. The upload session (TikTok's `upload_url`, Meta's video or container ID) is saved before any byte is sent. An outcome that cannot be proved after the last byte becomes `unconfirmed`. Instagram's `media_publish` runs from the processing check, once its container is `FINISHED`.
- **Links.** Publications keep the post's public link (`public_url`), so Night Studio opens it on the right site. TikTok gives one only for public posts that pass moderation.
- **Night Studio.** Settings → Publishing gets TikTok and Meta sections (keys, connect, setup steps). The Publish dialog lists every connected channel with its platform mark and shows only the fields and visibility choices that platform supports.

### Steps

| Step | Work | Acceptance |
| ---- | ---- | ---------- |
| 5.1 | Boundary: providers in contracts, runner and service; migration 036 (providers, `public_url`); per-provider caps; YouTube unchanged | Existing publishing tests pass unchanged in meaning |
| 5.2 | TikTok publisher and `tiktok` keys | Stub-transport tests for sign-in, refresh rotation, creator info, chunk plan, upload, status, refusals |
| 5.3 | Meta connector, Facebook and Instagram publishers, `meta` keys | Stub-transport tests for sign-in to Pages and Instagram accounts, Reels start/upload/finish, container publish, refusals |
| 5.4 | Night Studio: Settings sections, platform-aware Publish dialog, callback route, links | Browser tests against fixture routes for each platform |
| 5.5 | Docs: API, schema, setup guide for each platform | Links checked |

### Phase 5 record

29 November 2026, steps 5.1-5.5:

- Backend (`70ee46e`, `ea77752`): the provider-aware boundary, `TikTokPublisher`, `MetaSignIn`, `FacebookPublisher` and `InstagramPublisher`, the `tiktok` and `meta` key groups, per-platform daily caps, caption and visibility rules, migration 036 (`public_url`), and the second-channel check limited to one platform.
- Night Studio (`0a6d4e8`): TikTok and Instagram and Facebook sections in Settings → Publishing with setup guides and keys, `/oauth/{provider}/callback`, and a Publish dialog, rows, banners and bulk dialog that follow each channel's platform.
- Verification: 61 backend publishing tests (stub transports for every TikTok and Meta request; PostgreSQL for the Meta two-channel sign-in, per-platform drafts and refusals, refresh-token rotation, a post never published becoming `unconfirmed`, pasted links, and one clip on two platforms). Night Studio: 66 unit and 19 browser tests, including a Meta sign-in and an Instagram publish against the fixture.
- Not verified: any real request to TikTok or Meta. Whether Meta accepts `http://localhost` redirects for a Development-mode app is still open.

### For the owner, after it ships

Nothing here can be verified without real accounts. For each platform you want:

1. Create the developer app, add the redirect URI Night Studio shows and save its keys in Settings → Publishing.
2. Connect, then publish one approved clip privately (TikTok "Only me") and check it on the platform.
3. TikTok: request the Content Posting API audit to post publicly. Meta: keep the app in Development mode with yourself as admin, or go through App Review for other users.

## Decisions

29 November 2026, by the owner:

1. Audit and quota extension: applied for later, by the owner; bring-your-own Google projects until then.
2. `#Shorts` is in the default description template.
3. Deleting a published clip in ClipFarm leaves the YouTube video up, and Night Studio warns before deleting.
4. No per-user upload cap: with each user on their own Google project, the project's daily cap is theirs.

## Open questions (answered above)

1. When to apply for the ClipFarm project's audit and quota extension: the default mode publishes nothing publicly until it passes.
2. Default description template and whether `#Shorts` is included by default.
3. Should a published clip be locked against deletion in ClipFarm, or only warn that the YouTube video stays up?
4. Daily cap default: Google's 100 uploads, or lower to stay inside YouTube's own per-channel upload limits.
