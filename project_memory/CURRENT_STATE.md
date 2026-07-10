# Current State

## Project Position

- Long-term goal: a multi-agent Feishu meeting assistant.
- Current stage: the single-service bot has been refactored into a lightweight multi-agent architecture while keeping the existing Feishu webhook path.

## Implemented Today

- FastAPI still acts as the API Gateway:
  - `GET /health`
  - `POST /webhook/feishu/event`
  - `GET /auth/feishu/login`
  - `GET /auth/feishu/callback`
- A new multi-agent layer now exists under `app/agents`:
  - `orchestrator.py`
  - `chat_agent.py`
  - `document_agent.py`
  - `calendar_agent.py`
- The orchestrator now handles:
  - intent classification with DeepSeek
  - task routing to child agents
  - multi-intent splitting such as `document + calendar`
  - result aggregation
  - conversation state persistence
- A Redis state layer has been added:
  - `app/services/redis_service.py`
  - `app/services/state_manager.py`
- Redis key usage now follows:
  - `user:{user_id}:session`
  - `user:{user_id}:intent`
  - `user:{user_id}:history`
  - `user:{user_id}:result:{agent_name}`
- Existing functional paths were migrated into agents instead of being left inside `app/main.py`:
  - basic chat reply
  - Feishu document summary
  - uploaded file summary for chat-uploaded `.pdf` / `.docx` / `.txt` / `.md`
  - personal calendar query through user OAuth
- Calendar follow-up is now intended to rely on Redis intent/history state instead of old in-process memory.
- Mixed-intent execution is currently serial:
  - document first when document signals exist
  - calendar second when calendar signals exist

## Verified Runtime Status

- Python syntax check passed:
  - `python -m compileall app`
- The project virtual environment can now import:
  - `fastapi`
  - `pydantic-settings`
  - `redis`
- Import check passed for:
  - `app.main`
- Local config parsing passed for:
  - `REDIS_URL`
  - `ORCHESTRATOR_HISTORY_LIMIT`
  - `DEEPSEEK_SYSTEM_PROMPT`
- Redis package has been installed into `.venv`.
- As of 2026-07-10, the local runtime chain has been re-verified:
  - Redis reachable at `127.0.0.1:6379`
  - FastAPI healthy on `127.0.0.1:8000`
  - ngrok tunnel healthy on `https://breeches-rosy-charity.ngrok-free.dev`
  - real Feishu group tests passed for:
    - plain chat reply
    - document summary
    - uploaded file summary
    - personal calendar query
    - document todo -> calendar write after re-authorization

## Important Decisions

1. FastAPI webhook mode remains the main entry; SDK long connection mode is still not used.
2. Redis is now a required infrastructure dependency for the multi-agent state layer.
3. User OAuth token storage remains file-based for now:
   - `runtime_data/user_tokens.json`
4. Mixed-intent execution is serial, not parallel, to keep result passing simple and deterministic.
5. CalendarAgent now supports both:
   - querying personal meetings through `user_access_token`
   - creating calendar events from document todos or direct natural-language write requests
6. Calendar write currently uses a safe default scheduling policy when the user gives no explicit date:
   - default to the next day
   - start from `09:00`
   - create one 30-minute event per todo
7. When the orchestrator cannot get a valid plan from DeepSeek, it falls back to narrow business guardrails for `document`, `calendar`, and `chat`.

## Known Limits

1. The refactored app will fail at startup if Redis is not reachable.
2. Real Feishu verification has been re-run, but file-node-style knowledge-base links still need separate coverage if that path becomes important.
3. Existing saved user tokens may only have read scopes; users must re-authorize after adding calendar-create scope.
4. Calendar write currently does not infer complex time expressions like “明天下午 3 点” into exact slots yet.
5. User OAuth token storage is still local-file based and not suitable for multi-instance deployment.
6. Uploaded file summary currently targets files sent in chat messages; knowledge-base file nodes behind some `wiki` links may still require a separate download path.
7. Document summary still depends on Feishu document permissions and app scopes being correct.
8. The service still depends on the local machine plus ngrok.

## Important Paths

- Rules: `AGENTS.md`
- Current state: `project_memory/CURRENT_STATE.md`
- Bug log: `project_memory/BUGS.md`
- Runbook: `project_memory/RUNBOOK.md`
- Work log: `project_memory/WORKLOG.md`
- Next steps: `project_memory/NEXT_STEPS.md`
- App entry: `app/main.py`
- Orchestrator: `app/agents/orchestrator.py`
- Agent package: `app/agents`
- Redis service: `app/services/redis_service.py`
- State manager: `app/services/state_manager.py`
- Settings: `app/core/settings.py`

## Recommended Read Order

1. `AGENTS.md`
2. `project_memory/CURRENT_STATE.md`
3. `project_memory/NEXT_STEPS.md`
4. `project_memory/WORKLOG.md`
5. `project_memory/BUGS.md`
6. `project_memory/RUNBOOK.md` when startup or debugging is involved
