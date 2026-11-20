# ClipFarm

A planned hosted service for turning GTA VI streams into reviewable vertical clips.

**Current stage: repository setup and service-plan review.** Application implementation, an implementation plan, dependencies, containers and deployment have not been set up.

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

## Documentation

- [Documentation index](docs/README.md)
- [Project status and scope](docs/project-status.md)
- [Service plan - draft under review](docs/service-plan.md)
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

The next project step is to review and settle the service plan, then write an implementation plan. No software installation or agent login is required to review these documents.
