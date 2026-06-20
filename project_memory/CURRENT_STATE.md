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

## Important Decisions

1. This project currently uses webhook mode, not Feishu SDK long connection mode.
2. Feishu must use `Event Subscriptions -> Send events to developer server`, not callback configuration for this project path.
3. Encrypt Key is intentionally off for the current implementation.
4. Only text messages are handled right now.
5. No fallback or legacy compatibility logic should be added.

## Known Limits

1. The current runtime depends on the local machine and ngrok.
2. The ngrok public URL may change and then must be updated in Feishu console.
3. There is no persistent conversation memory, structured logging, monitoring, or multi-agent layer yet.
4. The service is not deployed to a fixed public environment yet.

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
