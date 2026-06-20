# Next Steps

## Current Priorities

### P0: make the current single-service path stable

1. End-to-end verify the new document summary path with a real Feishu `docx` link and a document-card-style message.
2. Confirm the app has the extra message query scopes needed for `message_id` retry extraction.
3. Add basic logging around event reception, DeepSeek calls, and Feishu replies.
4. Add startup self-checks so missing `.env` values or Feishu config mismatches fail early.
5. Move from local machine plus ngrok toward a more stable fixed environment.

### P1: make bot replies more controllable

1. Move system prompt and reply style into clearer configuration.
2. Return clearer error messages for document permission failures versus DeepSeek failures.
3. Add basic conversation memory so each reply is not fully stateless.

### P2: move toward the multi-agent goal

1. Define clear boundaries for `Orchestrator`, `NoteTaker`, and `TaskExtractor`.
2. Split interfaces and internal modules before introducing Redis or heavier orchestration.
3. Define structured inputs and outputs for note-taking and task extraction before choosing a shared state layer.

## Explicitly Not Doing Yet

1. No fallback for old flows.
2. No complex infrastructure just to look complete.
3. No mixing of webhook mode and SDK long connection mode on the same main path.

## Before Ending Any Future Task

1. Update `project_memory/CURRENT_STATE.md` if the real state changed.
2. Append completed work to `project_memory/WORKLOG.md`.
3. Re-prioritize `project_memory/NEXT_STEPS.md` if the next focus changed.
