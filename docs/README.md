# Documentation index

## Current project documents

| Document | Purpose | Status |
|---|---|---|
| [Repository reference](repository-guide.md) | Proposed workflow, repository structure, Git and local-file conventions | Reference |
| [Project status](project-status.md) | Current phase, completed setup and deferred work | Current |
| [Service plan](service-plan.md) | Proposed architecture, editorial worker, reliability and scaling | Draft under review |
| [Implementation plan](implementation-plan.md) | Local-first work packages, replaceable modules, observer and acceptance gates | Draft 2 under review |
| [Implementation review](reviews/implementation-plan-review.md) | Modularity, future ML, continuous observation, storage and scaling findings | Incorporated into draft 2; runtime checks pending |
| [Clip workflow comparison](workflows/clip-generation.md) | Actual iShowSpeed sample interventions and proposed automated replacements | Historical evidence and proposed workflow |
| [Video comparison](research/service-plan-video-review.md) | Evidence and recommendations from the reviewed tutorials | Research reference |
| [Upstream reference](references/upstream.md) | Source project, attribution and the earlier sample workflow | Reference |

The implementation draft starts with a saved-recording proof, then adds durable execution, API review, one live stream, Discord and a local pilot. Initial production stays on the current machine; gradual cloud migration is optional later work. The P2 offline prototype and P3/P4 saved-source service are implemented; remaining acceptance gates are documented separately and deployment remains deferred.

Repository conventions are in [AGENTS.md](../AGENTS.md). Onboarding and daily development are in [README.md](../README.md).

## Development evidence

- [P3/P4 local service, setup, API and remaining gates](p3-p4-service.md)
- [P3/P4 implementation review and verification](reviews/p3-p4-review.md)
- [P2 offline pipeline and remaining acceptance gates](p2-offline-pipeline.md)

- [P0 feasibility and open gates](p0-feasibility.md)
- [Local development and source-import details](local-development.md)

Development is authorized through P4. Earlier planning-stage descriptions refer to the initial drafting task; P5 live capture and later milestones remain deferred.

## P0 verification follow-up

- [Updated local feasibility and enforcement evidence](p0-feasibility.md)
- [Twitch application setup and bounded provider preflight](p0-twitch-preflight.md)
- [Editorial evaluation rubric and case index](evaluation/editorial-rubric.md)

## Current follow-up

- [Follow-up checklist and owner actions](todo.md)
- [Acceptance gate ledger](reviews/acceptance-gates.md)
- [Acceptance follow-up review and verification](reviews/acceptance-follow-up.md)

## Completed saved-source engineering

- [Scope and acceptance plan](engineering-completion-plan.md)
- [Completion record and limits](reviews/engineering-completion.md)
- [Automatic webcam-region framing](framing.md)
- [Evaluation workflow](evaluation-guide.md)
- [Real native processing recovery](reviews/native-processing-recovery.md)

## Live backend and frontend handoff

- [P5 local setup and commands](p5-live-service.md)
- [Sanitized watch example](live-watch.example.json)
- [P5 verification and remaining limits](reviews/p5-review.md)
- [Backend contracts for the frontend agent](frontend-backend-handoff.md)
