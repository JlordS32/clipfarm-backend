# Reproducible clip evaluation

Implemented 21 November 2026. This tool analyzes saved reports by default. It does not label missing footage, grant owner approval or launch model calls unless execution is explicit.

After syncing the lock and activating the environment:

```powershell
clipfarm-evaluate --help
clipfarm-evaluate docs/evaluation/development.manifest.json --output var/evaluations/development --store var/evaluation/artifacts
```

The development manifest references ignored artifacts on this machine. A fresh clone needs its own recordings/reports; missing sources are reported as unevaluated without downloading anything. Its total invocation budget is zero, so it cannot launch new work. The selected historical reports charge their recorded calls when imported; this is not a reconstruction of all past manual diagnostics or an account usage allowance.

## New cases

Copy [the template](evaluation/template.manifest.json), supply a permitted bounded local recording, actual duration, creator and original URL, and choose a stable output workspace. Paths inside a manifest resolve relative to that manifest. Sources must be at most 120 seconds and match the declared duration before model execution.

```powershell
clipfarm-evaluate docs/evaluation/template.manifest.json --output var/evaluations/my-cases --store var/evaluation/artifacts --execute --model gpt-5.6-sol
```

Use an account-available model and normal Codex sign-in. The model name is a tested example, not a guaranteed entitlement. --execute is required for new work; --rerun additionally requests reprocessing existing work within remaining budgets. --detector and --ranker select registered application implementations. There are no arbitrary dynamic imports or paid API fallbacks.

The manifest bounds case count, total invocations and per-source invocations (at most 3). A locked, persistent evaluation-ledger.json reserves calls before a runner starts. All supplied historical reports are accounted before any new execution is admitted. Renaming cases or changing configuration in the same workspace does not reset source-digest accounting. Unknown/ambiguous failures retain reservations. Keep the workspace and reports; do not delete the ledger or use a new output directory to pretend prior calls did not occur. The production service's PostgreSQL accounting remains separate and authoritative for service work.

## Labels and reports

Label the whole source independently before inspecting the model output. Record expected disposition, optional interval, reviewer/reason and development versus held-out split. The built-in pipeline runner does not pass expected labels into editorial prompts. The report separates detector coverage, selection/preview results, technical evidence, exact artifact digest/revision, usage/timing and versions.

Quality agreement/coverage metrics require an independent label and verified source. Non-independent or mismatched data remains descriptive and cannot earn quality scores. Missing positive, quiet or ordinary coverage is explicit; a successful command is not a passed quality gate.

Owner reviews identify an exact artifact digest and revision plus whether the whole output was viewed. Approval does not transfer to a replacement. The owner's earlier positive prototype feedback remains documented separately and has not been converted into a formal publishing approval.

Outputs are evaluation-report.json and evaluation-ledger.json beneath the explicit output workspace. Reports and media remain local and ignored. [The rubric](evaluation/editorial-rubric.md), [current gate ledger](reviews/acceptance-gates.md) and [engineering completion record](reviews/engineering-completion.md) explain the remaining quality work.
