# Editorial providers plan: Codex and Claude, signed in from Night Studio

Proposed 24 November 2026. Runtime selection and per-provider queue admission are implemented. The remaining work adds a Claude Code editorial runtime beside Codex and provider sign-in from Night Studio. See the [implementation log](logs/editorial-providers-impl.md) for verified changes and open gates.

## Goal

- The owner chooses Codex or Claude as the editor, per workspace default and per run, and each run keeps the editor it started with.
- Both run as tool-free, subscription-authenticated CLIs, exactly as Codex does today. No paid API fallback, account rotation or token extraction.
- The owner signs each provider in and out from Settings, sees whether it is signed in, and gets a clear prompt when a job is waiting on sign-in or quota.
- A quota or sign-in wait on one provider does not stop the other.

## Where it starts

| Area | Today |
|---|---|
| Contract | `EditorialAgent` (`select`, `assess`) in `features/editorial/contracts.py`; code validates every `Decision` and `PreviewAssessment` |
| Registry | `ComponentRegistry.agents` maps runtime ID `codex-tool-free-v1` to `CodexAgent` (`app/components.py`) |
| Runtime choice | Hardcoded `RUNTIME_POLICY_VERSION` at submission (`imports/submission.py`) and in the settings summary (`app/operational.py`); the run snapshot already stores `editorial_runtime` and `model` |
| Codex lockdown | `policy.py` pins `codex-cli 0.154.0`, disables about 50 features, restricts the bundled model catalogue; `codex login status` must report ChatGPT |
| Account state | One `account_state` row (`id=1`) gates all editorial admission |
| Sign-in | Only from a terminal on the host |

## Verified CLI facts

Read from `--help` on the installed CLIs, 24 November 2026. No login or model call was made.

| | Codex `codex-cli 0.154.0` | Claude Code `2.1.331` |
|---|---|---|
| Sign in | `codex login` (browser, local callback); `--with-access-token` and `--with-api-key` read stdin | `claude auth login` with `--claudeai` (subscription, default), `--console` (API billing), `--sso`, `--email` |
| Status | `codex login status` | `claude auth status --json` |
| Sign out | `codex logout` (to confirm) | `claude auth logout` |
| Long-lived token | Not offered | `claude setup-token` (requires a subscription) |
| Headless call | `codex exec` with output schema, `--image` per frame | `claude -p` with `--output-format json` or `stream-json`, `--json-schema`, `--input-format stream-json` |
| Tool lockdown | Feature switches and catalogue patch in `policy.py` | `--tools ""`, `--strict-mcp-config`, `--setting-sources` (empty), `--disable-slash-commands`, `--no-session-persistence`, `--system-prompt` |
| Not usable | - | `--bare`: it reads only `ANTHROPIC_API_KEY` or an API key helper and never subscription OAuth |

## Design

### Providers and runtimes

A provider is the account and CLI (`codex`, `claude`). A runtime is a pinned, locked-down way of calling it (`codex-tool-free-v1`, `claude-tool-free-v1`). The registry keeps one entry per runtime, and each runtime names its provider. Old runs keep resolving their recorded runtime, so earlier runtimes stay registered.

- `features/editorial/` gains a `providers/` subpackage per provider: `codex/` (the existing adapter and policy, moved) and `claude/` (new). Each exposes its agent, its lockdown policy, its sign-in adapter and its failure mapping through the feature's public API.
- Operational settings gain `editorial_runtime` (default `codex-tool-free-v1`) beside `default_model`, with a model list per runtime. Submission and scan picks record the selected runtime in the run snapshot instead of the constant.

### Claude adapter

`ClaudeAgent` mirrors `CodexAgent`: same instructions, task text and Pydantic schemas, same per-call workspace files (`schema-N.json`, `events-N.jsonl`, `execution-N.json`) and the same failure states.

- Command: `claude -p --model <model> --output-format stream-json --input-format stream-json --json-schema <schema> --tools "" --strict-mcp-config --setting-sources "" --disable-slash-commands --no-session-persistence --system-prompt <editorial instructions>`, run in the attempt workspace with the existing `run_editorial` process containment.
- Frames: sent as image content blocks in the stream-json user message, since there is no image flag. Gate: confirm the CLI accepts image blocks on stdin.
- Preflight: pinned `claude --version`; `claude auth status --json` must report a Claude subscription (not Console or API key), else `auth_required`.
- Environment: a Claude-specific allow-list that drops `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, `CLAUDE_CODE_USE_VERTEX` and any `apiKeyHelper`, so a call can never bill an API account. It sets the provider's own config directory (below).
- Evidence: parse the stream-json result event for completion, usage and errors. Any tool-use event fails the call as `Unexpected tool activity`, as Codex does. Map rate-limit and usage-limit errors to `waiting_quota`, authentication errors to `auth_required`, an unknown model to `blocked`; unrecognised failures stay ambiguous.

### Credentials on the host

Each provider's credential folder is configurable, and workers and sign-in always use the same one:

| Variable | When unset | When set |
|---|---|---|
| `CLIPFARM_CODEX_HOME` | The CLI's own folder (`CODEX_HOME`, else `~/.codex`) | Passed to Codex as `CODEX_HOME` |
| `CLIPFARM_CLAUDE_CONFIG_DIR` | The CLI's own folder (`CLAUDE_CONFIG_DIR`, else `~/.claude`) | Passed to Claude Code as `CLAUDE_CONFIG_DIR` |

- **Shared (unset, the local default).** ClipFarm uses the login the owner already has in a terminal, so a machine where both CLIs are signed in shows both as signed in with no extra step. On 24 November 2026 this machine reported `Logged in using ChatGPT` for Codex and `loggedIn: true`, `authMethod: claude.ai`, `subscriptionType: pro` for Claude. Signing out from Night Studio also signs the terminal CLI out, so the UI says so before it runs.
- **Dedicated (set, the server default).** An ignored, application-owned folder such as `~/.clipfarm/providers/codex`, kept apart from any personal login on the host. Moving to a server means signing in once there.

`GET /v1/editorial/providers` reports which mode each provider is in (`shared` or `dedicated`), never the path.

ClipFarm never reads, copies or returns the files in these folders. The database stores only status: provider, signed-in flag, plan type as the CLI reports it, last check time and last error code.

### Sign-in broker

A sign-in attempt is a short-lived process the API starts and a worker-independent state machine:
`starting → awaiting_owner → verifying → signed_in | failed | expired`.

- **Claude, subscription login.** Start `claude auth login --claudeai` in the provider folder, capture the sign-in URL it prints, show it in Night Studio. If the CLI asks for the code shown after approval, Night Studio collects it and the broker writes it to the CLI's stdin. Then `claude auth status --json` confirms it.
- **Claude, long-lived token.** Fallback when the interactive login cannot complete on a server: the owner runs `claude setup-token` on any signed-in machine and pastes the token once into a password field. The broker passes it to the CLI's supported store, or to workers as `CLAUDE_CODE_OAUTH_TOKEN`, kept in a file in the provider folder with owner-only permissions. It is never echoed, logged or stored in the database. Gate: confirm how Claude Code expects this token to be supplied.
- **Codex, browser login with callback relay.** Start `codex login` in the provider folder, capture the authorisation URL and the local callback port. The owner approves in any browser. That browser then fails to reach the server's `localhost` callback, so Night Studio asks the owner to paste the address it landed on. The broker forwards that request to the CLI's own local callback listener, and the CLI completes its normal exchange. Then `codex login status` confirms it. Gate: confirm the callback is a plain local HTTP listener the broker can reach, with no other host check.
- **Codex, access token.** `codex login --with-access-token` reads a token on stdin. Kept as a fallback only once its supported source is confirmed; ClipFarm does not take tokens out of another machine's `auth.json`.
- Attempts expire after 10 minutes and kill their process. One attempt per provider at a time. Starting a new one cancels the old.

### Account state per provider

Migration: `account_state` gains a `provider` key with one row per provider, seeded with the existing row as `codex`. Admission checks the row for the run's provider. Resume, quota reset and ambiguous-invocation blocks act on one provider. Invocation reservations record their provider. `GET /v1/agent/status` returns one entry per provider, plus the current fields for the default provider so the current frontend keeps working.

### API

All routes sit behind the owner bearer token. Responses never include URLs with credentials, tokens or file paths.

| Route | Purpose |
|---|---|
| `GET /v1/editorial/providers` | Per provider: installed CLI version and whether it matches the pinned one, signed in, plan type, credential mode (`shared` or `dedicated`), last check, account admission state, runtimes and models |
| `POST /v1/editorial/providers/{provider}/check` | Re-run the status command now |
| `POST /v1/editorial/providers/{provider}/sign-in` | Start an attempt; returns its ID, state, the sign-in URL and what the owner must do next |
| `GET /v1/editorial/sign-ins/{attempt_id}` | Poll an attempt |
| `POST /v1/editorial/sign-ins/{attempt_id}/complete` | Owner's step: `{ "code": "..." }` for Claude, `{ "callback_url": "..." }` for Codex |
| `POST /v1/editorial/providers/{provider}/token` | Claude long-lived token, write-only |
| `DELETE /v1/editorial/sign-ins/{attempt_id}` | Cancel an attempt |
| `POST /v1/editorial/providers/{provider}/sign-out` | Run the CLI's own logout |
| `POST /v1/operations/resume-account` | Gains an optional `provider` |

Changes of status publish dashboard events so Settings and the quota banner update live.

### Night Studio

- **Settings → General → Editor:** one row per provider with its status and plan ("Signed in · Claude Pro", "Signed in · ChatGPT"), CLI version (flagged when it does not match the pinned version), and Check plus either Sign in or Sign out. A provider already signed in shows as signed in on first load, with no sign-in step. In shared mode, Sign out first confirms that it also signs the terminal CLI out on this machine. The default editor (runtime) and default model pickers move here.
- **Sign-in dialog:** step 1 opens the provider's link in a new tab; step 2 collects the code or the landing address; a waiting state while the broker verifies; success closes and refreshes. The Claude token field is a password input with a plain explanation of `claude setup-token`.
- **Banners:** the out-of-quota banner and `auth_required` jobs name the provider and link to its Sign in.
- **Find moments and edits:** the model picker groups models by editor. Run detail shows which editor judged it, next to the editorial verdict.

### Security

- Sign-in routes are as sensitive as the owner token. Before a hosted deployment, the owner boundary needs TLS, a non-loopback bind decision and rate limiting on sign-in routes. Deployment remains deferred; this plan does not change the loopback default.
- `--console`, `--with-api-key` and any API key variable are rejected by the broker and stripped from worker environments. Adding paid API billing would be a separate owner decision.
- Sign-in attempts and their output stay in memory and in the provider folder; logs record state changes only.
- Prompts keep treating transcripts, chat and frames as untrusted evidence.

## Phases

Each phase is its own verified commit.

| Phase | Work | Acceptance |
|---|---|---|
| 0. CLI gates | On a scratch provider folder, confirm: Claude image blocks over stream-json, `--json-schema` output shape, error and usage events, how a `setup-token` token is supplied; Codex callback relay works end to end; both status commands' outputs. Needs a few real calls on the owner's subscriptions, with approval | A dated record in `docs/` of each answer; any failed gate changes the plan before code |
| 1. Runtime selection | Move Codex under `providers/codex`; `editorial_runtime` setting and snapshot; registry by runtime with provider | Existing runs unchanged; tests for snapshot and settings; Codex behaviour identical |
| 2. Account state per provider | Migration, admission, resume and status per provider; compatible `agent/status` | Quota on one provider leaves the other admitting; schema and API docs updated |
| 3. Claude adapter | `ClaudeAgent`, lockdown, environment, failure mapping, pinned version | Stubbed-CLI tests for success, tool activity, quota, auth and ambiguous failure; one bounded real call with approval |
| 4. Provider folders and status | Shared or dedicated credential folders for workers, `GET /v1/editorial/providers`, check | Unset variables reuse the existing terminal logins and report them signed in; set variables isolate them; status matches the CLI |
| 5. Sign-in broker | Attempts, Claude login and token, Codex callback relay, sign-out, events | Broker tests with stub CLIs; one real sign-in per provider on a scratch folder |
| 6. Night Studio | Editor settings, sign-in dialog, banners, model picker, run detail | E2E with fixture providers for each sign-in path |
| 7. Docs | API, schema, service setup, status, PRD requirement | Links checked |

## Open questions

1. Is a `setup-token` token accepted through `CLAUDE_CODE_OAUTH_TOKEN` alone, or does the CLI expect it stored another way?
2. Does Codex's browser login accept a relayed callback, and does it bind only to `localhost`?
3. Where does a supported Codex access token for `--with-access-token` come from? Until answered, that path is not built.
4. Should the workspace allow both editors at once, so a run can fall back to the other provider when one is out of quota? This plan assumes no automatic fallback; a choice per run only.
5. Do both subscriptions' terms cover the owner's own automated, server-hosted use? This plan assumes one owner using their own accounts for their own pipeline, as today.
