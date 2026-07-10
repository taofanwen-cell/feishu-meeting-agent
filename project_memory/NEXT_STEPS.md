# Next Steps

## Current Priorities

### P0: package the current version for interview use

1. Push the latest verified code to GitHub.
2. Keep 3 to 5 key screenshots that prove:
   - plain chat reply
   - document summary
   - uploaded file summary
   - personal calendar query
   - document todo -> calendar write
3. Prepare a short interview narrative covering:
   - why the project was split into multiple agents
   - how Redis stores context and prior results
   - why calendar read/write uses `user_access_token`
   - how OAuth scope changes require re-authorization

### P1: stabilize behavior and polish product decisions

1. Decide whether the default write policy should remain:
   - next day
   - `09:00` start
   - 30-minute sequential slots
2. Add stronger duplicate-control if repeated user retries become a real problem.
3. Improve write-path tracing/logging around:
   - source todos
   - target calendar
   - created event list
   - Feishu API failures
4. Decide whether user OAuth token storage should move from local file to Redis or a database.

### P2: extend from demo assistant toward richer scheduling

1. Upgrade calendar write from default slotting to richer time extraction and confirmation flow.
2. Add a new `NoteTaker` or `TaskExtractor` agent instead of overloading the current 3-agent split.
3. Decide whether to keep serial orchestration or move to DAG-style execution for larger workflows.
4. If needed, add a second document path for knowledge-base file nodes shared as `wiki` links.

## Explicitly Not Doing Yet

1. No fallback back to the old single-file routing implementation.
2. No SDK long connection mode mixed into the main webhook path.
3. No deployment to a fixed public server yet.
4. No multi-instance-safe token storage yet.

## Before Ending Any Future Task

1. Update `project_memory/CURRENT_STATE.md` if the real state changed.
2. Append completed work to `project_memory/WORKLOG.md`.
3. Re-prioritize `project_memory/NEXT_STEPS.md` if the next focus changed.
