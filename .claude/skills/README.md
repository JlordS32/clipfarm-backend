# Project skills

Claude Code skills used on this backend, committed so every contributor's Claude Code session loads them from `.claude/skills/`. They are copies of upstream skills; update one by replacing its folder with the newer upstream version.

| Skill | Used for | Source | License |
|---|---|---|---|
| `cloudflare` | Cloudflare product guidance and the backend security audit | [cloudflare/skills](https://github.com/cloudflare/skills) | Apache-2.0, see `cloudflare/LICENSE` |
| `python-performance-optimization` | Profiling and performance audits | [wshobson/agents](https://github.com/wshobson/agents) | MIT, see `python-performance-optimization/LICENSE` |
| `find-skills` | Finding and vetting further skills before installing them | [vercel-labs/skills](https://github.com/vercel-labs/skills) | MIT, see `find-skills/LICENSE` |

Two other skills used on this project are bundled with Claude Code and need no copy: `claude-api` (Anthropic SDK work for the API editor) and `dataviz` (charts).

Local Claude Code state in `.claude/` (such as `settings.local.json`) stays ignored by Git; only this folder is shared.
