# Contributing

Thanks for helping. For anything larger than a small fix, open an issue first so we can agree on the approach.

## Set up

Follow the setup in the [README](README.md), then read [architecture](docs/architecture.md) to find the module you need.

## Before you open a pull request

```powershell
ruff check src tests
ruff format --check src tests
mypy
python -m unittest discover -s tests -v
```

Set `CLIPFARM_TEST_DATABASE_URL` to a disposable PostgreSQL database to run the database tests too. They create and drop their own schemas. No test needs a real account or key.

- Keep each pull request to one change and say how you checked it.
- Follow [AGENTS.md](AGENTS.md) for code style, whether or not you use a coding agent.
- Update [the API reference](docs/api.md) when a route changes and [the schema](docs/schema.md) with every migration.
- Keep the notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) when you reuse someone's code.
- Never commit `.env` files, API keys, account details or other people's footage.

By contributing, you agree that your work is released under the [MIT License](LICENSE).
