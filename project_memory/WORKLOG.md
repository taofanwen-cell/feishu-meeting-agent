# Worklog

## Logging Convention

1. Put newer entries near the top.
2. Only record work that was actually completed or verified.
3. If an old conclusion becomes wrong later, add a new note instead of silently rewriting history.

## 2026-07-06

- Fixed a document-context follow-up bug in the multi-agent flow:
  - Redis already contained the previous document result
  - but `DocumentAgent` only recognized narrow phrases like `刚才那个文档`
  - a real user message like `把刚才文档里的待办加到日历里` therefore failed to reuse saved context
- Expanded follow-up recognition in:
  - `app/agents/document_agent.py`
  - added `刚才文档`
  - added broader previous-document follow-up detection based on `文档 + 待办` or `文档 + 刚才/上个/前面`
- Expanded calendar write trigger phrases in:
  - `app/agents/calendar_agent.py`
  - added phrases such as `加到日历` and `加到日历里`
- Upgraded calendar write from explanation-only into a real create-event path:
  - `app/agents/calendar_agent.py`
  - `app/services/feishu.py`
  - `app/services/user_tokens.py`
  - `app/core/settings.py`
- Added user-calendar event creation through Feishu Calendar OpenAPI:
  - create event under the authorized user identity
  - default to the next day at `09:00`
  - create one 30-minute slot per todo
  - use `message_id:index` as the idempotency key
- Added a write-scope guard:
  - existing read-only tokens are now detected
  - the bot prompts the user to re-authorize when `calendar-create` scope is missing
- Updated OAuth scope defaults so new authorizations request calendar-create capability.
- Added the first uploaded-file summary path for Feishu chat messages:
  - download message file resources through Feishu IM resource API
  - extract text from `.pdf`, `.docx`, `.txt`, `.md`
  - feed extracted text into the existing structured summary flow
- Added local parsing support in:
  - `app/services/document_parser.py`
- Added `pypdf` to runtime dependencies for PDF extraction.

- Fixed a Feishu mention-cleanup edge case after the multi-agent refactor:
  - some incoming group messages arrived as plain text like `@AgentTest_1 你好123`
  - the callback body did not include a structured `mentions` array for the bot
  - ChatAgent therefore received the bot display name as part of the user text
- Added a configurable bot display-name cleanup path:
  - `FEISHU_BOT_DISPLAY_NAMES`
  - `app/main.py::normalize_incoming_user_text(...)`
- Updated `.env` and `.env.example` with the current bot display name:
  - `AgentTest_1`

- Refactored the project from single-file routing into a multi-agent structure under `app/agents`:
  - `orchestrator.py`
  - `chat_agent.py`
  - `document_agent.py`
  - `calendar_agent.py`
- Added Redis-backed state management:
  - `app/services/redis_service.py`
  - `app/services/state_manager.py`
- Changed `app/main.py` so it now acts mainly as:
  - FastAPI API Gateway
  - Feishu webhook entry
  - OAuth entry/callback holder
  - orchestrator caller
- Migrated existing capabilities into child agents instead of leaving them in `app/main.py`:
  - basic chat
  - document summary
  - personal calendar query
- Added orchestrator behaviors:
  - intent classification with DeepSeek
  - routing guardrails for `chat / document / calendar`
  - serial mixed-intent execution
  - result aggregation
- Added Redis settings and dependency:
  - `REDIS_URL`
  - `REDIS_SESSION_TTL_SECONDS`
  - `REDIS_HISTORY_TTL_SECONDS`
  - `REDIS_RESULT_TTL_SECONDS`
  - `ORCHESTRATOR_HISTORY_LIMIT`
  - `redis>=5.2,<9.0`
- Rewrote `.env.example` and updated `.env` so new runtime fields are visible and the old malformed prompt line is gone.
- Verified Python syntax by compiling:
  - `python -m compileall app`
- Verified virtual environment imports for:
  - `redis`
  - `app.main`
- Confirmed an environment prerequisite for the new architecture:
  - local Redis was not listening on `127.0.0.1:6379`
  - therefore the post-refactor end-to-end Feishu retest is still pending

## 2026-06-21

- Diagnosed the post-OAuth personal-calendar failure where the bot said:
  - `当前授权用户没有可访问的飞书日历`
- Confirmed with the saved real `user_access_token` that the user actually had a primary calendar.
- Fixed a response-shape parsing bug in `app/services/feishu.py`:
  - the calendar list API was being read with the wrong nesting assumption
- Retested locally and confirmed:
  - `list_user_calendars(...)` returns the user primary calendar
  - `get_user_target_calendar(...)` resolves successfully
- Restarted the local FastAPI service after the fix.

## 2026-06-21

- Diagnosed the Feishu OAuth page error:
  - `重定向 URL 有误`
  - error code `20029`
- Confirmed the runtime callback URL was:
  - `https://breeches-rosy-charity.ngrok-free.dev/auth/feishu/callback`
- Set `FEISHU_OAUTH_REDIRECT_URI` explicitly in `.env` and `.env.example`.
- Re-verified the public authorization entry after restart and confirmed the generated authorize URL now carries the explicit callback URL.

## 2026-06-21

- Diagnosed the Feishu OAuth page error:
  - `user_profile 有误`
  - error code `20043`
- Confirmed the runtime OAuth scope list was too aggressive for the current app configuration.
- Removed `user_profile` from the runtime OAuth scope and restarted the local service.
- Re-verified that the public authorization entry now redirects to Feishu OAuth with the reduced scope list.

## 2026-06-21

- Upgraded the calendar query path from bot-visible calendars toward the real personal-calendar architecture based on `user_access_token`.
- Added a local OAuth login entry:
  - `/auth/feishu/login`
- Added a local OAuth callback entry:
  - `/auth/feishu/callback`
- Added local user token persistence and refresh handling in:
  - `app/services/user_tokens.py`
- Added current config fields for OAuth and local token storage:
  - `APP_PUBLIC_BASE_URL`
  - `FEISHU_OAUTH_REDIRECT_URI`
  - `FEISHU_OAUTH_REDIRECT_PATH`
  - `FEISHU_OAUTH_SCOPE`
  - `FEISHU_OAUTH_STATE_TTL_SECONDS`
  - `USER_TOKEN_STORE_PATH`
  - `USER_ACCESS_TOKEN_REFRESH_BUFFER_SECONDS`
- Changed the calendar conversation path so the bot now:
  - asks for authorization when the sender has not granted access yet
  - queries the sender’s personal calendar after authorization
  - refreshes user tokens automatically when needed
- Verified local route-level behavior:
  - `/auth/feishu/login` returns a 302 redirect to the Feishu OAuth page
  - the generated authorize URL contains the current callback URL and OAuth scopes
- Added the strategy note:
  - `C:\ProgramData\Project_Test\问题\2026-06-21-user-access-token-个人日历授权方案.md`

## 2026-06-21

- Investigated the calendar routing issue where:
  - `我什么时候有会议` fell back to generic chat
  - `明天呢` could not inherit the previous calendar topic
  - `我明天有会议吗` did not reliably hit the calendar query path
- Added relative date recognition for:
  - `今天`
  - `明天`
  - `后天`
  - `大后天`
- Added a lightweight in-memory conversation context keyed by `chat_id + sender_id`.
- Changed ambiguous calendar routing so the bot now asks for a date instead of dropping into generic DeepSeek chat.
- Restarted the local FastAPI service so the webhook path now runs the new calendar logic.
- Added the incident note:
  - `C:\ProgramData\Project_Test\问题\2026-06-21-日历查询缺少上下文承接与相对日期识别.md`
- Rewrote the project bug ledger into a clean file:
  - `project_memory/BUGS.md`
- Verified local function-level checks for:
  - `我什么时候有会议`
  - `明天呢`
  - `我明天有会议吗`
- Verified Python syntax by compiling:
  - `app/main.py`
  - `app/services/feishu.py`
  - `app/services/deepseek.py`
  - `app/core/settings.py`
  - `app/models/feishu.py`

## 2026-06-21

- Investigated the incident where the bot did not reply in the Feishu group.
- Confirmed the primary root cause was not business logic:
  - local FastAPI service was offline
  - local ngrok process was offline
  - Feishu therefore had no reachable webhook target
- Found and fixed a secondary configuration risk in `.env` where:
  - `DEEPSEEK_SYSTEM_PROMPT`
  - `HTTP_TIMEOUT_SECONDS`
  had been merged into one malformed line
- Added a long-term bug ledger:
  - `project_memory/BUGS.md`
- Added a detailed incident note:
  - `C:\ProgramData\Project_Test\问题\2026-06-21-机器人不回复-本地服务离线与-ngrok-回调断链.md`

## 2026-06-21

- Added calendar query support for messages such as:
  - `我今天有什么会议`
  - `今天日程`
  - `今天安排`
- Extended `app/services/feishu.py` with:
  - listing bot-accessible calendars
  - choosing a target calendar
  - listing events within a time range
- Added calendar configuration fields:
  - `FEISHU_CALENDAR_DEFAULT_ID`
  - `CALENDAR_TIMEZONE_NAME`
  - `CALENDAR_TIMEZONE_OFFSET_HOURS`
- Verified by real Feishu API calls that the current `tenant_access_token` identity sees `AgentTest_1` as its primary calendar.
- Verified that calendar event listing works with `page_size=50`, and recorded the `page_size=20` validation pitfall.
- Rewrote the touched core files into clean UTF-8 content while preserving the existing single-service structure:
  - `app/main.py`
  - `app/services/feishu.py`
  - `app/services/deepseek.py`
  - `app/core/settings.py`
- Added the strategy note:
  - `C:\ProgramData\Project_Test\问题\2026-06-21-飞书日历查询设计分叉与修复方案.md`
- Verified local compile success with:
  - `python -m compileall app`

## 2026-06-20

- Fixed the bug where document-card-style messages could fall back to normal chat instead of document summary.
- Added support for extracting document links from:
  - `text` message markdown hyperlinks
  - `post` rich text hyperlink tags
- Added a retry path that queries Feishu message detail by `message_id` when the callback body does not expose the real document link.
- Improved document-summary miss handling so the bot now returns an actionable message instead of a generic external-link answer.

## 2026-06-20

- Added document summary support for Feishu doc links.
- Current implementation supports:
  - direct `/docx/` links
  - `wiki` links that resolve to `docx`
- Added Feishu document fetching through:
  - `docx/v1/documents/{document_id}`
  - `docx/v1/documents/{document_id}/raw_content`
  - `wiki/v2/spaces/get_node`
- Added a DeepSeek document summary path with configurable prompt and content length cap.
- Added explicit handling for unsupported legacy `/docs/` links.
- Verified local compile success and link parsing behavior.
- End-to-end Feishu document summary has not been verified yet.

## 2026-06-20

- Added the long-running memory structure under `project_memory`.
- Added `CURRENT_STATE.md`, `RUNBOOK.md`, `WORKLOG.md`, and `NEXT_STEPS.md`.
- Rewrote `AGENTS.md` into a clean, machine-readable version and added memory maintenance rules.
- Locked in the rule that future tasks should read memory files first and update them after major changes.

## 2026-06-20

- Configured local Git identity:
  - `user.name=taofanwen-cell`
  - `user.email=taofanwen@gmail.com`
- Created the first commit: `8b01c11 feat: bootstrap feishu bot with deepseek reply`
- Renamed the branch to `main`
- Bound the remote repository:
  - `https://github.com/taofanwen-cell/feishu-meeting-agent.git`
- Pushed successfully through local proxy `127.0.0.1:7897`

## 2026-06-20

- Verified that the bot can reply to `@AgentTest_1` in a Feishu group.
- Verified the full chain:
  - Feishu group message
  - event subscription
  - local FastAPI service
  - ngrok forwarding
  - DeepSeek reply generation
  - Feishu reply delivery

## 2026-06-19

- Bootstrapped the FastAPI project in `C:\ProgramData\Project_Test\feishu_agent`
- Integrated Feishu event callback handling, Feishu reply API, and DeepSeek reply generation
- Added `.env.example`, `.gitignore`, `requirements.txt`, and `start.ps1`
- Chose webhook mode as the current main path instead of continuing with mixed SDK long connection work
