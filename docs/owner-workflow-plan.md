# Owner workflow backend changes

## Baseline

The backend is a modular monolith with PostgreSQL job and scan ledgers, shared local artifact storage, and supervised API, scanner and worker processes. The manual workflow separates recording discovery, owner picks and clip production. Owner review is bound to a rendered revision. Existing activity events and process heartbeats serve different purposes.

## Implementation plan

| Work | Design | Acceptance |
|---|---|---|
| Owner edits | Accept a revision-bound command with optional trim, layout, captions and notes. Queue a worker render against the existing source and evidence, keep revision history and fence stale submissions. Notes are owner feedback. Direct trim, layout and caption changes should not require a model call. | A new version can be played and reviewed. Older versions remain available. Concurrent edits and stale IDs cannot overwrite a revision. Failure retains the prior playable version. |
| Deletion and storage | Expose artifact usage against the enforced quota. Keep lifecycle history while removing deleted items from active views. Coordinate artifact reclamation through existing storage locks and durable references. | Deletion cannot remove shared files or active inputs. A deleted clip cannot be opened through the clip API. Usage reflects reclaimed bytes. |
| SSE | Stream authenticated change events from durable server state with resumable cursors and idle heartbeats. Use the existing snapshots for initial state and reconnect recovery. | Clients receive a committed change and can resume after a disconnect. Idle clients release database connections between reads. |
| Quality figures | Aggregate recording scan candidates, picks and clip review outcomes. Define denominators explicitly and retain counts alongside rates. | Fixture totals match the API. Empty datasets have a predictable response. Multiple revisions do not inflate clip counts. |

Implement the backend contracts and update the API and schema references. Document changes and verification in the implementation log. Dashboard consumption belongs to a separate frontend workstream.
