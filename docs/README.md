# Project documentation

Active documentation describes the current local backend. The Night Studio frontend lives in its own repository. Completed plans, handovers, implementation logs, research and dated test records are in [archive](archive/README.md).

| Document | Use it for |
|---|---|
| [Development](development.md) | Environment setup, daily checks, running on your own recording, dependencies and reproducibility |
| [PRD](PRD.md) | Product scope, user journeys, requirements, acceptance and release boundaries |
| [Current status](project-status.md) | Implemented capabilities, limits and next work |
| [Architecture](architecture.md) | Current workflow, module ownership and persistence boundaries |
| [API reference](api.md) | All HTTP routes, payloads, responses, errors and pagination |
| [Database schema](schema.md) | Tables, ownership, allowed values, invariants and migration rules |
| [Service setup](service-setup.md) | PostgreSQL, workers, API configuration, recovery and retention commands |
| [Windows install](windows-install.md) | What the installer sets up, where files live, updating, removing and fixing problems |
| [Live setup](live-service.md) | Watch configuration, observer/coordinator/recorder/moment processes and rolling buffer |
| [Watch example](live-watch.example.json) | Sanitized channel configuration |
| [Production setup (draft)](setup.md) | Proposed hosts, editorial CLIs, PostgreSQL, backups and network access for running beyond a development machine |
| [Editorial providers plan](editorial-providers-plan.md) | Proposed: Claude beside Codex as the editor, and provider sign-in from Night Studio |
| [API keys plan](api-keys-plan.md) | Proposed: encrypted keys pasted in Night Studio (Twitch first), and Anthropic, OpenAI and OpenRouter API editors with key checks |
| [Publishing plan](publishing-plan.md) | YouTube Shorts publishing: phases 1-3 implemented against stubbed Google endpoints; Phase 0 (a real Google project and test upload) waits on the owner |
| [Live clipping plan](live-clipping-plan.md) | An automated clip factory from live streams: supervision (L1), automation rules (L2) and live chat with ranked moments (L3) implemented; budgets, AI review, publishing and endurance proposed |
| [L0 live checks](logs/2026-11-29-live-l0-checks.md) | Dated record: an hour of live recording measured on the owner's laptop, and the chat, viewer and replay-timing answers |
| [Framing](framing.md) | Conservative webcam-region estimation and supported layouts |
| [Evaluation guide](evaluation-guide.md) | Existing-report analysis and explicit bounded evaluations |
| [Editorial rubric](evaluation/editorial-rubric.md) | Independent labels and quality-review requirements |
| [Edge case audit](edge-case-audit.md) | Potential bugs and edge cases found on 25 November 2026, not yet fixed |
| [Test gaps](test-gaps.md) | Core logic without unit tests, measured on 25 November 2026 at 87% line coverage |
| [Follow-up](todo.md) | Outstanding decisions and deferred work |
| [Attribution](references/upstream.md) | Upstream source and required license notice |
| [Operational events](operational-events.md) | Named log events, severity, and whether Night Studio shows a toast |

Onboarding is in [the root README](../README.md) and daily development is in [development](development.md). Agent coding rules are in [AGENTS.md](../AGENTS.md). P6 Discord and P7 operational pilots are deferred.
