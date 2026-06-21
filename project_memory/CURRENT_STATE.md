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
- Calendar query flow has been added:
  - detect messages such as `我今天有什么会议`, `今天日程`, `今天安排`
  - detect messages such as `我明天有会议吗`
  - detect ambiguous questions such as `我什么时候有会议`
  - return an OAuth authorization link when the sender has not granted calendar access yet
  - query the sender’s own calendar after OAuth succeeds
- Calendar follow-up support has been added:
  - detect ambiguous questions such as `我什么时候有会议`
  - ask the user which day to query instead of falling back to generic chat
  - continue short follow-up turns such as `明天呢`
  - support direct relative-date questions such as `我明天有会议吗`
- User OAuth flow has been added:
  - local login entry: `/auth/feishu/login`
  - local callback entry: `/auth/feishu/callback`
  - local token store: `runtime_data/user_tokens.json`
  - automatic user token refresh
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
- The document summary path has passed local compile and parsing checks, but still needs one fully verified real Feishu document retest.
- The old tenant-based calendar query path passed local compile plus live Feishu API checks.
- Live API verification confirmed that the current `tenant_access_token` identity sees the bot calendar `AgentTest_1` as its primary calendar.
- The calendar follow-up routing has passed local function-level checks for:
  - `我什么时候有会议`
  - `明天呢`
  - `我明天有会议吗`
- The OAuth login route has passed local route-level checks and correctly redirects to the Feishu authorization URL.

## Important Decisions

1. This project currently uses webhook mode, not Feishu SDK long connection mode.
2. Feishu must use `Event Subscriptions -> Send events to developer server`, not callback configuration for this project path.
3. Encrypt Key is intentionally off for the current implementation.
4. No fallback or legacy compatibility logic should be added.
5. The current document summary path only supports modern `docx` documents and wiki nodes that resolve to `docx`.
6. If document links are embedded in card-style or rich text messages, the app may also need message-detail query permissions to recover the real link.
7. The personal-calendar path now uses `user_access_token` after OAuth.
8. The bot-calendar path based on `tenant_access_token` still exists in the Feishu service layer, but personal queries no longer rely on it.
9. The new calendar follow-up memory is intentionally lightweight and in-process only.

## Known Limits

1. The current runtime depends on the local machine and ngrok.
2. The ngrok public URL may change and then must be updated in Feishu console.
3. Document summary still depends on Feishu app scopes and document-level permissions being granted correctly.
4. There is no persistent conversation memory, structured logging, monitoring, or multi-agent layer yet.
5. The service is not deployed to a fixed public environment yet.
6. The OAuth callback URL must match the current ngrok/public URL exactly, or user authorization will fail.
7. The follow-up memory is not shared across restarts and expires automatically after a short TTL.
8. The user token store is local-file based and not suitable for multi-instance deployment yet.

## Important Paths

- Rules: `AGENTS.md`
- Current state: `project_memory/CURRENT_STATE.md`
- Bug log: `project_memory/BUGS.md`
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
4. `project_memory/WORKLOG.md`
5. `project_memory/BUGS.md`
6. `project_memory/RUNBOOK.md` when startup or debugging is involved
