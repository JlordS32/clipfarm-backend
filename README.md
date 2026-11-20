# ClipFarm

A planned local-first service for turning GTA VI streams into reviewable vertical clips.

**Current stage: P2 offline prototype.** Source import, transcription, detection, bounded editorial calls, native rendering and review reports are implemented. Acceptance and P0 isolation/quality gates remain open. Live service, containers and deployment remain deferred.

## Proposed workflow

```text
Monitor a selected stream
  -> capture footage and chat
  -> detect candidate moments
  -> transcribe and prepare visual evidence
  -> subscription-authenticated agent makes editorial decisions
  -> scripts render and validate the clip
  -> owner reviews the result
```

The initial model-access choice is a subscription-authenticated Codex worker using the owner's ChatGPT account. The service will start with one stream and allow capacity to grow through configuration and additional workers. Discord and a local frontend are planned interfaces to the same backend.

The first detector uses the current heuristics behind replaceable detection/ranking contracts. A persistent source observer will watch configured channels and request capture automatically. Later ML implementations can use the same versioned handoffs while capture, durable jobs and review stay independent.

Initial production will run on the owner's current Windows machine after local validation. Cloud hosting is an optional later migration, with backend components moved gradually through the existing boundaries.

## Documentation

- [Documentation index](docs/README.md)
- [Project status and scope](docs/project-status.md)
- [Service plan - draft under review](docs/service-plan.md)
- [P2 offline pipeline and commands](docs/p2-offline-pipeline.md)
- [Implementation plan - local-first draft](docs/implementation-plan.md)
- [Implementation review - modules, observer, ML and storage](docs/reviews/implementation-plan-review.md)
- [iShowSpeed sample and proposed automated workflow](docs/workflows/clip-generation.md)
- [Video workflow comparison - research](docs/research/service-plan-video-review.md)
- [Upstream project and earlier sample](docs/references/upstream.md)
- [Project instructions for agents](AGENTS.md)

## Repository structure

```text
ClipFarm/
  AGENTS.md
  README.md
  .gitignore
  .gitattributes
  .editorconfig
  docs/
    README.md
    project-status.md
    service-plan.md
    implementation-plan.md
    reviews/
      implementation-plan-review.md
    workflows/
      clip-generation.md
    research/
      service-plan-video-review.md
    references/
      upstream.md
```

## Git and local files

Remote: [JlordS32/ClipFarm](https://github.com/JlordS32/ClipFarm).

```powershell
rtk git status
rtk git diff
rtk git remote -v
```

The ignore rules cover credentials, local environment files, Python environments/caches, recordings, generated artifacts, model downloads, runtime data and local agent state. Commit lockfiles and sanitized configuration examples when those are introduced during implementation.

P0/P1 development is authorized; follow the recorded milestone gates before expanding scope. The proposed first increment produces one clip from saved footage with bounded editorial decisions; durable jobs, live capture and Discord follow. Deployment remains later work. No software installation or agent login is required to review these documents.

Development commands and current limitations: [local development](docs/local-development.md).
