
# API keys and LLM API editors (proposed)

Status: implemented. Phase 1 (secret store and Twitch) on 25 November 2026; phases 2-4 (Anthropic, OpenAI, OpenRouter and compatible editors, spending guard, sample-moment test) on 26 November 2026. Decision: the spending guard limits tokens per month rather than dollars, because only OpenRouter reports a charge and a price table would drift; OpenRouter's reported cost is shown alongside.

## Goal

1. Let the owner paste every API key into Night Studio. No API key or provider credential lives in `.env` any more: the Twitch client ID and client secret first, then LLM provider keys.
2. Add LLM API editors beside the subscription CLIs (Codex, Claude Code): Anthropic, OpenAI and OpenRouter, each through its own official SDK.
3. Check a pasted key before it is accepted: it authenticates, and the chosen model can do what the editor needs.

API editors bill per token. They are an explicit owner choice per model, never a fallback when a subscription runs out of quota.

## Where it starts

- Twitch reads `CLIPFARM_TWITCH_CLIENT_ID` and `CLIPFARM_TWITCH_APP_TOKEN` from the environment (`features/providers/twitch.py`, `TwitchCredentials.from_env`). Health reports only whether the client ID is set.
- The editor contract is narrow: `select(packet, directory) -> Decision` and `assess(packet, decision, directory) -> PreviewAssessment`, with a per-job call budget, execution metadata files and failure states (`auth_required`, `waiting_quota`, `blocked`). `ClaudeAgent` and the Codex agent implement it by running a CLI.
- `features/editorial/models.py` maps model IDs to a runtime (`claude-tool-free-v1`, the Codex policy). Settings pick the default model, and a scan can name one.
- The evidence packet is text (transcript, moment, framing) plus sampled JPEG/PNG frames. The Claude adapter already turns it into one user message with base64 images, under a 5 MB per-frame limit.

## Design

### 1. Secret store (`features/credentials`)

A small feature with a typed public API: `put(name, value)`, `get(name) -> str | None`, `describe(name) -> SecretSummary`, `delete(name)`. Other features import only that API.

**Storage.** PostgreSQL table `stored_secrets` (migration 027): `name` (primary key, from a fixed allow-list), `ciphertext bytea`, `nonce bytea`, `key_version int`, `last_four text`, `fingerprint text` (first 8 hex characters of a keyed hash), `checked_at`, `check_result jsonb`, `created_at`, `updated_at`. The plaintext is never stored, logged, cached in the browser or returned by any route.

**Encryption.** AES-256-GCM through the `cryptography` package. The secret's name is the associated data, so a ciphertext copied onto another row does not decrypt. Each write uses a fresh random 96-bit nonce.

**Master key.** One random 256-bit key, kept outside the database, so a database dump or backup alone does not reveal secrets. Every machine that shares the database and decrypts keys must hold the same master key.

Where a machine reads the master key comes from a `MasterKeySource` contract, selected by `CLIPFARM_SECRETS_KEY_SOURCE` in validated configuration:

| Source                            | Fits                                                                            | Notes                                                                                                                                                                                                                |
| --------------------------------- | ------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `keyring` (default on desktops) | Windows (Credential Manager), macOS (Keychain), Linux desktops (Secret Service) | Protected by the OS login. Headless Linux usually has no Secret Service, so use another source there                                                                                                                 |
| `file`                          | Linux servers, Docker and Kubernetes secrets, systemd credentials               | `CLIPFARM_SECRETS_KEY_FILE` names a file. The backend refuses it if other users can read it (POSIX mode stricter than 0600; on Windows, an ACL check)                                                              |
| `env`                           | Simple hosts, CI                                                                | `CLIPFARM_SECRETS_KEY` (base64). Weakest, because environments leak into process listings and crash reports                                                                                                        |
| Cloud KMS (later)                 | Cloud hosting                                                                   | Envelope encryption: the KMS wraps the master key and the database holds only the wrapped copy. Fits AWS KMS, Google Cloud KMS and Azure Key Vault behind the same contract. Not built until cloud hosting is chosen |

Without a configured source, the store refuses writes with a setup message. It never generates a key into an unprotected file.

**Same key on every machine.**

- The first machine creates the key: `clipfarm secrets init` (or it is created on first save).
- `clipfarm secrets export-key` prints the key once, behind a confirmation, for moving it into another machine's source. `clipfarm secrets import-key` reads it from standard input, never from a command-line argument, and stores it in that machine's source.
- The database keeps a key check row: a keyed hash of the master key and its `key_version`, never the key. Each process verifies its master key against that row at startup. A machine with a missing or different key fails with "This machine's secrets key does not match the database". It does not produce garbage or overwrite rows.
- Health reports per process: `secrets: ready | locked | mismatched`, never the key.

**Only machines that need keys get the master key.** The editorial worker needs LLM keys. Whichever process calls Helix needs Twitch keys. Recorders, renderers and capture nodes do not, so they run without a master key and never decrypt anything. The backend never sends decrypted keys over the network to other nodes. Each node that needs a key decrypts it locally.

`key_version` allows rotation: `clipfarm secrets rotate-key` re-encrypts every row under a new key and writes the new key check row. Machines still on the old key report `mismatched` until they import the new one. Until rotation finishes, the old version stays readable.

**Who can read.** Only backend processes running as the owner: API, worker, scanner and live observer. They decrypt on use and keep plaintext only for the length of a call. The worker supervisor already strips `CLIPFARM_API_TOKEN` from child environments. API keys follow the same rule: no child process (yt-dlp, ffmpeg, the CLIs) receives them.

**No `.env` for keys.** The store is the only source of API keys and provider credentials. `CLIPFARM_TWITCH_CLIENT_ID` and `CLIPFARM_TWITCH_APP_TOKEN` are removed from the code and `.env.example`, and no environment fallback exists. To move an existing install, run `clipfarm secrets import-env` once. It reads the old variables, runs the same checks as Settings, and stores the values that pass. It then tells the owner to delete those lines from `.env`. If the variables are still set afterwards, startup warns that they are ignored. Health reports `configured` or `missing` per secret, never the value.

**What stays outside the GUI.** A few bootstrap values cannot come from the GUI, because they are needed before the store or the GUI can work: the database URL, the master key source (and `CLIPFARM_SECRETS_KEY` / `CLIPFARM_SECRETS_KEY_FILE` where that source is used), and the API bearer token that Night Studio's gateway uses. These are deployment configuration, not API keys.

### 2. Allowed secrets

| Name                                             | Used by                                                                                    | Check before accepting                                                                                                                                                                                             |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `twitch.client_id` + `twitch.client_secret`  | Twitch metadata, thumbnails                                                                | Saved as a pair. The backend requests an app access token with them (client credentials flow), then one Helix call (`GET /helix/users?login=twitch`) with that token must return 200                             |
| `twitch.app_token`                             | Helix calls                                                                                | Not entered by anyone. Obtained and stored by the backend from the pair above                                                                                                                                      |
| `anthropic.api_key`                            | Anthropic editor                                                                           | List models through the Anthropic SDK, then confirm the chosen model                                                                                                                                               |
| `openai.api_key`                               | OpenAI editor                                                                              | Retrieve the chosen model through the OpenAI SDK                                                                                                                                                                   |
| `openrouter.api_key`                           | OpenRouter editor                                                                          | OpenRouter key endpoint, then the model's listing                                                                                                                                                                  |
| `compatible.base_url` + `compatible.api_key` | Custom OpenAI-compatible endpoint (Ollama, LM Studio, vLLM, Groq, Together, DeepSeek, xAI) | Saved as a pair; the key may be empty for local servers. List models at the base URL. The model must then pass the sample-moment probe before it can be selected, because these servers publish no capability data |

The allow-list is code, not data. Arbitrary names are refused, so the store cannot become a general key-value dump.

**Twitch app token lifecycle.** The backend owns the app token. It stores the token encrypted, with its expiry, and requests a new one from the client ID and secret when the expiry is near or Helix returns 401. One process refreshes at a time, under a database advisory lock, so several nodes do not fight over it. If the secret itself is refused, Twitch features report `auth_required` and Settings shows "Twitch credentials were refused". Replacing the client secret discards the stored token.

### 3. Compatibility checks

A key is saved only after its check passes. The check runs server-side with the candidate value in memory. A failed check stores nothing and returns a reason the owner can act on.

1. **Shape.** Length bounds, no whitespace or control characters. Expected prefixes give a hint only, never a hard rule, because providers change their formats.
2. **Authentication.** One cheap authenticated read through the provider's SDK (table above). 401/403 means "This key was refused". A network failure is "Could not reach the provider", and the key is not saved.
3. **Model capability.** For each editor model the owner enables on that provider, the model must exist for this key and must accept image input and structured (JSON schema) output. Sources:
   - OpenRouter publishes both in its model listing (input modalities and supported parameters).
   - Anthropic and OpenAI: a maintained allow-list in `features/editorial/models.py` of model IDs known to support both. Any other ID is refused for now.
4. **Live probe (optional, owner-triggered).** "Test with a sample moment" sends one tiny fixed packet (one small frame, short transcript) and validates the response against the `Decision` schema. It costs a few cents, so it is never automatic, and the button says so.

Results are stored in `check_result` with the time, so Settings can show "Checked 2 hours ago - Claude Sonnet 5.5 ready". Saving a new model selection re-runs step 3 only.

### 4. API editors (`features/editorial/providers/api`)

One adapter per SDK, each implementing the same `select` / `assess` contract as `ClaudeAgent`:

| Provider                 | SDK                                   | Structured output                                        | Images                                                          |
| ------------------------ | ------------------------------------- | -------------------------------------------------------- | --------------------------------------------------------------- |
| Anthropic                | `anthropic`                         | JSON schema output format                                | base64 image blocks (reuses the Claude adapter's frame encoder) |
| OpenAI                   | `openai`                            | Responses API with a strict JSON schema                  | base64 data-URL image inputs                                    |
| OpenRouter               | `openai` with OpenRouter's base URL | JSON schema response format, on models that list support | data-URL images                                                 |
| Custom OpenAI-compatible | `openai` with the owner's base URL  | JSON schema response format, proven by the probe         | data-URL images                                                 |

OpenRouter and custom endpoints are OpenAI-compatible, so they share the OpenAI adapter with a different base URL, headers and capability source. Anthropic stays on its own SDK.

The custom base URL must be `http` or `https`. A local address (`localhost`, a private network) is allowed, because local model servers are the main use; this is an owner-only setting. The base URL is not secret and is shown in full.

Shared rules, matching the CLI editors:

- Same `EDITORIAL_INSTRUCTIONS`, same evidence packet, and the same pydantic validation of the response before use. Transcripts and chat stay data, never instructions.
- The same call budget, timeout, and execution metadata (model, runtime, prompt version, tokens, elapsed). Cost is also recorded when the provider reports it.
- Failure mapping: 401 is `auth_required`, 429 and "insufficient credit" are `waiting_quota`, 5xx and timeouts are a retryable failure, and schema violations are `ambiguous`.
- Runtime IDs `anthropic-api-v1`, `openai-api-v1` and `openrouter-api-v1` are recorded with each stage result, so later evaluation can tell API output from CLI output.
- No automatic retries beyond the existing stage retry. No switching providers mid-job.

Model IDs are namespaced so a model is never ambiguous between a subscription and the API: `api:anthropic/claude-sonnet-5-5`, `api:openai/<id>`, `api:openrouter/<vendor>/<model>`, `api:compatible/<model>`. Unprefixed IDs keep their current meaning (CLI runtimes).

### 5. Spending guard

Per-provider monthly budget in Settings (optional, in the provider's currency). Before each call the worker compares month-to-date recorded cost with the budget. Over budget, it stops with `waiting_quota` and the reason "API budget reached", like a subscription limit. It does not move to another provider.

### 6. HTTP API

All routes sit behind the existing owner bearer token and its rate limit.

- `GET /v1/secrets`: every allowed secret with `configured`, `source`, `last_four`, `fingerprint`, `checked_at` and a check summary. Never the value.
- `POST /v1/secrets/{name}`: body `{ "value": "..." }` (Twitch takes both fields together). Runs the check, then stores the key. Returns 422 with a reason on a failed check and stores nothing.
- `POST /v1/secrets/{name}/check`: re-runs the check against the stored value.
- `DELETE /v1/secrets/{name}`.
- `POST /v1/editorial/api-models/{provider}/probe`: the optional paid live probe.
- Request bodies holding secrets are excluded from the API's operational event fields. The existing log scrubbing stays as a second line of defence.

### 7. Night Studio

The Settings page gets a "Keys" section:

- One row per secret: name, status (Not set / Saved / Refused), `•••• last4`, checked time, and buttons Replace, Check and Remove. A value is entered in a password field, sent once, and the field is cleared. It is never shown again.
- Twitch shows client ID and client secret as one form. The client ID is not secret, so it is shown in full after saving; the client secret is not. The managed app token shows only its expiry.
- Editor model picker: API models appear under their provider, only when that provider's key is saved and checked. Each entry is labelled "API, billed per token", with the budget beside it.
- The gateway's allow-list adds the new routes. Its own logging never records request bodies.

### 8. Security summary

| Threat                               | Mitigation                                                                                                                  |
| ------------------------------------ | --------------------------------------------------------------------------------------------------------------------------- |
| Database dump or backup leaks        | Ciphertext only. The master key lives in the OS credential store or the host's secret mechanism                             |
| A node with the wrong master key     | Startup verifies the key against the key check row and refuses to decrypt or write                                          |
| Capture or render nodes compromised  | They hold no master key and never receive decrypted keys                                                                    |
| Master key copied between machines   | Only through `export-key` / `import-key` over standard input, never as a command argument or in logs                    |
| Key shown back in UI or logs         | Write-only API. `last_four` and fingerprint only. Log scrubbing redacts credential patterns and URL user information      |
| Browser compromise reads stored keys | No route returns them, and the browser never stores them                                                                    |
| Child processes inherit keys         | Keys are decrypted only in-process for SDK calls and never put in a child environment                                       |
| Arbitrary or oversized writes        | Fixed name allow-list, length bounds, owner token, rate limit                                                               |
| Row swapping between secrets         | Name bound as associated data in AES-GCM                                                                                    |
| Silent paid usage                    | API editors only when chosen per model. No fallback from subscriptions. Optional monthly budget. Paid probe only on request |
| Lost master key                      | Settings shows "Key store locked". The owner re-enters keys; the plan never tries to recover them                           |

### 9. Other people's installs and open source

Each install is its own owner: its own database, master key and API keys. Nothing about keys is shared between installs or shipped in the repository.

- **Nothing built in.** The code has no default, demo or fallback keys. `.env.example` holds only bootstrap configuration, with no key entries, and tests use stubbed SDK clients with no real keys.
- **First run.** A new install has no keys. Settings shows "Keys" with each one Not set, and features that need a missing key say which key to add instead of failing. The master key is created on the first save, with a source picked automatically: `keyring` where the OS has a credential store, otherwise a setup message naming `file` or `env`.
- **Any OS.** `keyring` covers Windows, macOS and Linux desktops. `file` covers headless Linux and containers. None of this is Windows-only.
- **Providers optional.** Every provider can be absent. YouTube development needs no keys, as today. Twitch needs its keys. An install with no API keys can still use the CLI editors or the editor-free mode.
- **Contributors.** Docs explain how to add keys in Settings and how to run tests without real keys. A contributor's keys stay in their own install's database and key source, both ignored by Git.
- **Leak checks.** Repository hygiene keeps `.env`, runtime databases and key files ignored. A pre-commit or CI secret scan (for example gitleaks) is worth adding before the repository goes public.

One install serving several people, each with their own keys, is a different model: it needs user accounts, per-user key rows and per-user budgets. The app currently has one owner token. That model is not in this plan; see Open questions.

## Phases

1. **Secret store and Twitch.** Migration 027, `features/credentials`, the `keyring`, `file` and `env` master key sources, key check row, `init` / `export-key` / `import-key` / `rotate-key`, routes, Twitch client ID and secret with backend-managed app tokens, the environment variables removed, `clipfarm secrets import-env`, Settings "Keys" with Twitch. Tests: encrypt/decrypt round trip, associated-data mismatch, allow-list refusal, check failure stores nothing, values never appear in responses or logs, token refresh on expiry and on 401, one refresher under the lock.
2. **Anthropic API editor.** Add the `anthropic` dependency, an adapter, the model allow-list, key check, and runtime and failure mapping. Tests use a stubbed SDK client: schema validation, failure states, budget, image encoding.
3. **OpenAI, OpenRouter and custom endpoints.** Add the `openai` dependency, one adapter with three configurations, the OpenRouter capability check from its model listing, the required probe for custom endpoints, and namespaced model IDs in the picker.
4. **Spending guard and live probe.** Cost recording, monthly budget, and the probe button.

Each phase updates `docs/api.md`, `docs/schema.md`, `docs/setup.md` and the operational events list, and lands as its own commit.

## Open questions

- Will people share one install (one server, several users, each with their own keys), or will each person run their own install? Separate installs need nothing beyond this plan. A shared install needs user accounts first.
- Budget currency: OpenRouter reports credits in USD, while Anthropic and OpenAI usage is computed from token prices the backend would need to maintain.
