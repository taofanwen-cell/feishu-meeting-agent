# Current State

## Project Position

- Long-term goal: a multi-agent Feishu meeting assistant.
- Current stage: stabilize a single-service base that can receive Feishu messages and reply through DeepSeek.

## Implemented Today

- FastAPI service entry lives in `app/main.py`.
- Health endpoint: `GET /health`
- Feishu webhook endpoint: `POST /webhook/feishu/event`
- Feishu integration already covers:
  - tenant access token
  - event reception
  - reply by message ID
- DeepSeek integration already covers chat completion replies.
- Document summary flow has been added:
  - parse Feishu `/docx/` links directly
  - resolve `wiki` links to `docx` when the wiki node points to a docx document
  - fetch document title and raw text content from Feishu doc APIs
  - send the content to DeepSeek for structured summary
- Incoming message parsing has been strengthened:
  - supports plain `text` messages
  - supports rich `post` messages with hyperlink tags
  - can retry link extraction by querying message detail with `message_id`
- Startup script is ready in `start.ps1`.
- Environment loading is ready through `.env`.

## Verified Runtime Status

- The local service has already run successfully on `127.0.0.1:8000`.
- The end-to-end path has already been verified once in a Feishu group:
  - `@AgentTest_1` in the group
  - Feishu event reaches the local FastAPI service
  - DeepSeek generates a reply
  - Feishu sends the reply back to the group
- Git has already been initialized and pushed to GitHub.
- The new document summary path has passed local compile and parsing checks, but has not yet been fully verified end to end with a real Feishu document link.
- The specific bug where document-card-style messages fell back to generic LLM chat has been fixed in code, but still needs one real Feishu retest.

## Important Decisions

1. This project currently uses webhook mode, not Feishu SDK long connection mode.
2. Feishu must use `Event Subscriptions -> Send events to developer server`, not callback configuration for this project path.
3. Encrypt Key is intentionally off for the current implementation.
4. Only text messages are handled right now.
5. No fallback or legacy compatibility logic should be added.
6. The current document summary path only supports modern `docx` documents and wiki nodes that resolve to `docx`.
7. If document links are embedded in card-style or rich text messages, the app may also need message-detail query permissions to recover the real link.

## Known Limits

1. The current runtime depends on the local machine and ngrok.
2. The ngrok public URL may change and then must be updated in Feishu console.
3. Document summary still depends on Feishu app scopes and document-level permissions being granted correctly.
4. There is no persistent conversation memory, structured logging, monitoring, or multi-agent layer yet.
5. The service is not deployed to a fixed public environment yet.

## Important Paths

- Rules: `AGENTS.md`
- Current state: `project_memory/CURRENT_STATE.md`
- Runbook: `project_memory/RUNBOOK.md`
- Work log: `project_memory/WORKLOG.md`
- Next steps: `project_memory/NEXT_STEPS.md`
- App entry: `app/main.py`
- Settings: `app/core/settings.py`
- Feishu service: `app/services/feishu.py`
- DeepSeek service: `app/services/deepseek.py`
- Startup script: `start.ps1`

## Recommended Read Order

1. `AGENTS.md`
2. `project_memory/CURRENT_STATE.md`
3. `project_memory/NEXT_STEPS.md`
4. `project_memory/RUNBOOK.md` when startup or debugging is involved
