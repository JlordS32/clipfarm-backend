# Project documentation

Recent backend work is covered by the [owner workflow plan](owner-workflow-plan.md) and [implementation log](log/README.md).

Active documentation describes the current local backend and the next separately delegated frontend. Historical plans, research and dated test records are in [archive](archive/README.md).

| Document | Use it for |
|---|---|
| [PRD](PRD.md) | Product scope, user journeys, requirements, acceptance and release boundaries |
| [Current status](project-status.md) | Implemented capabilities, limits and next work |
| [Architecture](architecture.md) | Current workflow, module ownership and persistence boundaries |
| [API reference](api.md) | All HTTP routes, payloads, responses, errors and pagination |
| [Database schema](schema.md) | Tables, ownership, allowed values, invariants and migration rules |
| [Production setup (draft)](setup.md) | Proposed hosts, editorial CLIs, PostgreSQL, backups and network access for running beyond a development machine |
| [Service setup](service-setup.md) | PostgreSQL, workers, API configuration, recovery and retention commands |
| [Live setup](live-service.md) | Watch configuration, observer/coordinator/recorder/moment processes and rolling buffer |
| [Watch example](live-watch.example.json) | Sanitized channel configuration |
| [Frontend handoff](frontend-backend-handoff.md) | Backend contracts and display/control semantics for the frontend agent |
| [Evaluation guide](evaluation-guide.md) | Existing-report analysis and explicit bounded evaluations |
| [Editorial rubric](evaluation/editorial-rubric.md) | Independent labels and quality-review requirements |
| [Framing](framing.md) | Conservative webcam-region estimation and supported layouts |
| [Detection roadmap](detection-roadmap.md) | Proposed dialogue, payoff ranking and chat nominators for Find moments; Claude Code owns implementation |
| [Follow-up](todo.md) | Outstanding decisions and deferred work |
| [Attribution](references/upstream.md) | Upstream source and required license notice |

Onboarding and daily development are in [the root README](../README.md). Agent coding rules are in [AGENTS.md](../AGENTS.md). P6 Discord and P7 operational pilots are deferred; frontend development belongs to a separate agent.
