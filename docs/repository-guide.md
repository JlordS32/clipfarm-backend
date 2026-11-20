# Repository reference

Project direction, repository organization and Git/local-file conventions live here. For installation and daily development, use the [setup guide](../README.md).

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

## Repository structure

```text
ClipFarm/
  AGENTS.md
  README.md
  .gitignore
  .gitattributes
  .editorconfig
  pyproject.toml
  uv.lock
  src/clip_factory/
  tests/
  licenses/
  docs/
    README.md
    repository-guide.md
    local-development.md
    p0-feasibility.md
    p2-offline-pipeline.md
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
git status
git diff
git remote -v
```

The ignore rules cover credentials, local environment files, Python environments/caches, recordings, generated artifacts, model downloads, runtime data and local agent state. Commit lockfiles and sanitized configuration examples when those are introduced during implementation.

Development is authorized through P2; follow the recorded milestone gates before expanding scope. Durable jobs, live capture and Discord follow in later phases. Deployment remains later work. No software installation or agent login is required just to review the documentation.

Development commands and current limitations: [local development](local-development.md).
