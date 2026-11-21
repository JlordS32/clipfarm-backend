# Repository reference

Use [the root setup guide](../README.md) for onboarding and [architecture](architecture.md) for module ownership. The repository is [JlordS32/ClipFarm](https://github.com/JlordS32/ClipFarm).

```text
ClipFarm/
  AGENTS.md                 Agent rules
  CLAUDE.md                 Exact copy of AGENTS.md
  README.md                 Setup and daily development
  pyproject.toml            Sole editable dependency declaration
  uv.lock                   Exact generated resolution
  src/clip_factory/
    app/                    CLI, API and process composition
    features/               Business-domain modules with public APIs
    infrastructure/         PostgreSQL connection/migration adapter
  tests/                    Unit and native integration checks
  licenses/                 Attribution notices
  docs/
    README.md               Active documentation index
    PRD.md                  Product requirements
    api.md                  HTTP reference
    evaluation/             Rubric and reproducible manifests
    references/             Active attribution
    archive/                Historical plans/research/verification
```

## Git and local data

```powershell
git status
git diff
git remote -v
```

Commit coherent verified units with their documentation. Do not change Git identity/history or push unless requested. Commit pyproject.toml and uv.lock together for dependency changes. Manage dependencies with uv; do not maintain a competing requirements export.

Credentials, .env, .venv, generated media, model downloads, PostgreSQL state, artifacts, caches and local agent state remain ignored. Use ignored var/ for project-local experiments. Runtime roots are configurable; do not put recordings or database/model files into source control. Sanitized watch/evaluation examples are tracked.

Keep current project instructions and operating information in active docs. Move superseded plans and dated reports into archive instead of appending contradictory status sections. Update relative links after moves and keep AGENTS.md/CLAUDE.md byte-identical.
