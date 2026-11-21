# P0 Twitch provider preflight

> Archived historical document. It may describe superseded behavior or old acceptance status. Use [active documentation](../README.md) for current instructions.


Status: owner application registration and bounded authenticated preflight completed on 21 November 2026. Adapter implementation remains later work. Public YouTube is the selected development path and does not require this setup. This is a bounded authentication/status check, not the P5 observer, chat integration or recorder.

## Register the backend application

Use your own account in the [Twitch developer console](https://dev.twitch.tv/console/apps). Verify your email and enable 2FA, then register a uniquely named ClipFarm development application. Follow [Twitch's registration instructions](https://dev.twitch.tv/docs/authentication/register-app/). For a local placeholder redirect, use http://localhost and add it in the console; the app-token flow below does not run a redirect callback. Choose the applicable integration category and a confidential backend application type where that option is offered. Keep its secret on the backend, outside versioned files.

The owner must complete sign-in, 2FA and any CAPTCHA personally. Note the Client ID and generate a client secret. Do not send either the secret or access token through chat. Creating a replacement secret invalidates the previous one.

## Request a process-local app token

Twitch's [client credentials flow](https://dev.twitch.tv/docs/authentication/getting-tokens-oauth/#client-credentials-grant-flow) supports server-to-server requests using a client ID and secret. Run this in your local PowerShell terminal; the secret is entered through a hidden prompt and the returned token is assigned without printing it:

```powershell
$env:CLIPFARM_TWITCH_CLIENT_ID = Read-Host 'Twitch Client ID'
$twitchSecretInput = Read-Host 'Twitch Client Secret' -AsSecureString
$twitchSecret = [System.Net.NetworkCredential]::new('', $twitchSecretInput).Password
try {
    $twitchToken = Invoke-RestMethod -Method Post -Uri 'https://id.twitch.tv/oauth2/token' -TimeoutSec 15 -Body @{
        client_id = $env:CLIPFARM_TWITCH_CLIENT_ID
        client_secret = $twitchSecret
        grant_type = 'client_credentials'
    }
    $env:CLIPFARM_TWITCH_APP_TOKEN = $twitchToken.access_token
} finally {
    Remove-Variable twitchSecret, twitchSecretInput -ErrorAction SilentlyContinue
}
Remove-Variable twitchToken -ErrorAction SilentlyContinue
```

These variables last for this terminal and its future child processes; they do not update an already-running Codex app. Do not paste literal secrets into command history or echo the environment. Tokens expire; obtaining one does not implement renewal or a persistent production credential store. The editorial environment allowlist excludes these variables.

## Bounded checks

Use an existing channel login selected for evaluation. The example prompts for it instead of assuming a channel is currently live:

```powershell
$twitchLogin = Read-Host 'Existing channel login to check'
$twitchQuery = [Uri]::EscapeDataString($twitchLogin)
$twitchHeaders = @{
    'Client-Id' = $env:CLIPFARM_TWITCH_CLIENT_ID
    Authorization = "Bearer $env:CLIPFARM_TWITCH_APP_TOKEN"
}
$twitchValidation = Invoke-RestMethod -Uri 'https://id.twitch.tv/oauth2/validate' -TimeoutSec 15 -Headers @{
    Authorization = "OAuth $env:CLIPFARM_TWITCH_APP_TOKEN"
}
if ($twitchValidation.client_id -ne $env:CLIPFARM_TWITCH_CLIENT_ID) { throw 'Twitch client/token mismatch' }
$twitchUsers = Invoke-RestMethod -Uri "https://api.twitch.tv/helix/users?login=$twitchQuery" -Headers $twitchHeaders -TimeoutSec 15
$twitchStreams = Invoke-RestMethod -Uri "https://api.twitch.tv/helix/streams?user_login=$twitchQuery" -Headers $twitchHeaders -TimeoutSec 15
[pscustomobject]@{
    checked_at = [DateTimeOffset]::UtcNow
    user_found = @($twitchUsers.data).Count -gt 0
    live = @($twitchStreams.data).Count -gt 0
    category = ($twitchStreams.data | Select-Object -First 1).game_name
    stream_id = ($twitchStreams.data | Select-Object -First 1).id
}
```

Only the final sanitized observation is output. This manual diagnostic does not create a persisted capture intent. Use the official [Get Users](https://dev.twitch.tv/docs/api/reference/users) and [Get Streams](https://dev.twitch.tv/docs/api/reference/streams) endpoint references when implementing P5.

Record these cases with sanitized responses and UTC check times:

- Valid existing offline channel: user exists, streams array empty.
- Valid live channel: broadcast identity and category present. A missing category is unknown, not proof of GTA VI eligibility.
- Unknown/unavailable login: users array empty; do not conflate it with a confirmed offline existing user.
- Missing/invalid token or a failed request: auth/dependency error, never an offline observation. One unauthenticated request already returned HTTP 401 in the P0 diagnostic.

The authenticated cases below were validated on 21 November 2026: matching client/token, existing offline and live users, live category metadata, an unavailable user and invalid-token 401. The saved sanitized report is output/evaluation/twitch-preflight/summary.json. The following commands remain a manual reproduction guide. A live observation alone does not prove offline transitions, chat access, playback resolution or continuous operation; those are P5/P7 checks. Do not use borrowed credentials, playback tokens or unrestricted channel discovery to bypass this prerequisite.

When finished, clear local temporary values if you no longer need them:

```powershell
Remove-Variable twitchHeaders, twitchValidation, twitchUsers, twitchStreams -ErrorAction SilentlyContinue
Remove-Item Env:CLIPFARM_TWITCH_APP_TOKEN -ErrorAction SilentlyContinue
Remove-Item Env:CLIPFARM_TWITCH_CLIENT_ID -ErrorAction SilentlyContinue
```
