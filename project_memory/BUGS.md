# Bugs

## Usage Rule

1. Put newer bug entries near the top.
2. Record symptom, root cause, fix, and prevention.
3. If a bug was only suspected but not confirmed, mark it clearly.
4. If a conclusion changes later, add a new note instead of silently rewriting history.

## 2026-07-06 - Previous document context existed in Redis but follow-up phrase was too narrow

### Symptom

1. A previous document summary had already been stored in Redis
2. The user then said:
   - `把刚才文档里的待办加到日历里`
3. The bot incorrectly replied as if it could not find any previous document context

### Confirmed Root Cause

1. `user:{user_id}:result:document` did exist and still contained the previous document result
2. The failure was not state loss
3. The real problem was phrase recognition:
   - `DocumentAgent` only matched narrow follow-up phrases such as `刚才那个文档`
   - it did not match the more natural phrase `刚才文档`
4. A second small issue existed in `CalendarAgent`:
   - write-intent phrases covered `添加到日历`
   - but not `加到日历里`

### Fix Used

1. Expanded previous-document follow-up recognition in:
   - `app/agents/document_agent.py`
2. Added broader context cues such as:
   - `刚才文档`
   - `文档 + 待办`
   - `文档 + 刚才/上个/前面`
3. Expanded calendar write trigger phrases in:
   - `app/agents/calendar_agent.py`
   - added `加到日历`
   - added `加到日历里`

### Prevention

1. Do not confuse “上下文没存住” with “上下文触发词没命中”
2. For multi-turn LLM products, validate not only canonical phrases, but also natural spoken variants
3. When Redis shows the previous result still exists, debug the routing and phrase-detection layer before blaming the state layer

## 2026-07-06 - Feishu bot mention sometimes arrives as plain text instead of structured mention

### Symptom

1. The bot did reply
2. But for a message like:
   - `@AgentTest_1 你好123`
3. ChatAgent answered as if the literal bot name were part of the user question, for example:
   - `看起来你提到了 @AgentTest_1 ...`

### Confirmed Root Cause

1. The old cleanup logic only removed bot mentions when Feishu callback payload contained a structured `mentions` array
2. A later real callback showed a different payload shape:
   - message text arrived directly as `@AgentTest_1 你好123`
   - no structured `mentions` array was present
3. The bot display name therefore leaked into the downstream LLM prompt

### Fix Used

1. Added a second-stage text normalization step in:
   - `app/main.py`
2. Added configurable bot display names in:
   - `app/core/settings.py`
   - `.env`
   - `.env.example`
3. Current config key:
   - `FEISHU_BOT_DISPLAY_NAMES`

### Prevention

1. Do not assume all Feishu `@bot` events arrive in one stable payload shape
2. Validate both:
   - structured mention callback
   - plain-text bot-name callback
3. Keep bot display-name cleanup configurable instead of hardcoding the runtime value deep inside business logic

## 2026-07-06 - Multi-agent version cannot start when Redis is not running

### Symptom

1. After the multi-agent refactor, the app can no longer start successfully
2. Startup fails before webhook handling begins
3. Local port check showed:
   - `127.0.0.1:6379`
   - `TcpTestSucceeded=False`

### Confirmed Root Cause

1. The new multi-agent architecture introduced Redis as a required state layer
2. App startup now pings `REDIS_URL`
3. Local Redis was not running, so startup would fail before FastAPI could serve requests

### Fix Used

1. Added an explicit Redis dependency to `requirements.txt`
2. Added Redis config fields into:
   - `.env`
   - `.env.example`
   - `app/core/settings.py`
3. Added a clearer startup error in:
   - `app/services/redis_service.py`
4. Updated `project_memory/RUNBOOK.md` so future startup checks include Redis reachability

### Prevention

1. Before starting the refactored app, always verify Redis is reachable at `REDIS_URL`
2. Treat Redis as part of the minimum local stack, not an optional extra
3. Keep startup docs synchronized with architecture changes

## 2026-06-21 - OAuth scope contains invalid or unavailable permission

### Symptom

1. Clicking the authorization link opened the Feishu OAuth page
2. The page returned an error similar to:
   - `user_profile 有误，请修改后重试`
   - error code `20043`

### Confirmed Root Cause

1. The runtime OAuth scope contained `user_profile`
2. For the current app configuration, that permission was not accepted by the authorization page
3. OAuth therefore failed before the browser could even redirect back to the local callback URL

### Fix Used

1. Removed `user_profile` from:
   - `.env`
   - `.env.example`
   - the default settings in `app/core/settings.py`
2. Kept only the minimal personal-calendar OAuth scopes needed for the current flow:
   - `offline_access`
   - `auth:user.id:read`
   - `calendar:calendar:readonly`
   - `calendar:calendar.event:read`
3. Restarted the local FastAPI service so the new authorization link used the updated scope list

### Prevention

1. Keep OAuth scope as small as possible
2. Add only the permissions that are necessary for the current feature
3. If the Feishu authorization page rejects a scope name, verify both:
   - the runtime `scope` parameter
   - the app permissions enabled in Feishu developer console

## 2026-06-21 - OAuth redirect URL mismatch

### Symptom

1. Clicking the authorization link opened the Feishu OAuth page
2. The page returned an error similar to:
   - `重定向 URL 有误，请联系应用管理员`
   - error code `20029`

### Confirmed Root Cause

1. The runtime authorization URL used this callback:
   - `https://breeches-rosy-charity.ngrok-free.dev/auth/feishu/callback`
2. Feishu developer console had not yet accepted this exact callback URL, or the configured value did not match character-for-character
3. OAuth therefore failed before the browser could redirect back to the local callback endpoint

### Fix Used

1. Set `FEISHU_OAUTH_REDIRECT_URI` explicitly in `.env`
2. Re-verified the public authorization entry and the generated `redirect_uri`
3. Prepared the exact callback URL that must be entered in Feishu developer console

### Prevention

1. Do not rely on inferred callback URLs when debugging OAuth
2. Keep the callback URL explicit in local config during ngrok-based development
3. Any time ngrok changes, update both:
   - Feishu event subscription URL
   - Feishu OAuth callback URL

## 2026-06-21 - Feishu calendar list parsed with the wrong response shape

### Symptom

1. OAuth authorization succeeded
2. The bot still replied:
   - `当前授权用户没有可访问的飞书日历`

### Confirmed Root Cause

1. The real Feishu user calendar API did return a primary calendar
2. The service layer validated the OpenAPI response and then returned the original wrapped payload
3. The caller logic expected a different nesting level at one point during refactoring and interpreted the calendar list as empty

### Fix Used

1. Kept the standard OpenAPI response structure intact in the bearer GET helper
2. Retested with the saved `user_access_token`
3. Confirmed that:
   - `list_user_calendars(...)` returns 1 calendar
   - `get_user_target_calendar(...)` resolves the user primary calendar correctly

### Prevention

1. When integrating third-party APIs, test with real responses before assuming an empty result means missing permission
2. Keep response validation and response unwrapping responsibilities separate
3. When a helper changes response shape, retest every upstream caller that reads nested fields

## 2026-06-21 - Calendar follow-up lost context

### Symptom

1. `我什么时候有会议` fell back to generic chat
2. `明天呢` did not inherit the previous calendar topic
3. `我明天有会议吗` did not reliably hit the calendar query path

### Confirmed Root Cause

1. The first version only recognized explicit “today” schedule phrases
2. There was no lightweight conversation context for calendar follow-up turns
3. Messages that missed the calendar route fell back to generic DeepSeek chat

### Fix Used

1. Added relative date parsing for:
   - `今天`
   - `明天`
   - `后天`
   - `大后天`
2. Added a short-lived in-memory conversation context keyed by `chat_id + sender_id`
3. For ambiguous schedule questions like `我什么时候有会议`, the bot now asks for a date instead of dropping into generic chat
4. For follow-up turns like `明天呢`, the bot can now continue the previous calendar topic

### Prevention

1. Do not validate schedule features with only single-turn phrases
2. Always include:
   - direct query
   - ambiguous query
   - follow-up query
3. When a feature depends on follow-up turns, add explicit context handling instead of hoping the base LLM will infer routing

### Related Detailed Note

- `C:\ProgramData\Project_Test\问题\2026-06-21-日历查询缺少上下文承接与相对日期识别.md`

## 2026-06-21 - Bot silent in Feishu group

### Symptom

- `@AgentTest_1 我今天有什么会议` sent successfully
- Bot did not reply at all

### Confirmed Root Cause

1. Local FastAPI service was not running
2. Local ngrok process was not running
3. Feishu webhook therefore had no reachable local callback target

### Secondary Risk Found During Diagnosis

1. `.env` had a malformed line where `DEEPSEEK_SYSTEM_PROMPT` and `HTTP_TIMEOUT_SECONDS` were merged together
2. This was not the primary cause of total silence in this incident, but it is a configuration hazard

### Fix Used

1. Restarted local `uvicorn`
2. Restarted local `ngrok`
3. Verified local `/health`
4. Verified ngrok public `/health`
5. Reminded to update Feishu event subscription URL when the ngrok domain changes
6. Rewrote `.env` into a clean UTF-8 layout

### Prevention

1. Before testing in Feishu, always check `http://127.0.0.1:8000/health`
2. Confirm `python/uvicorn/ngrok` processes exist
3. Confirm Feishu console still points to the current ngrok URL
4. After editing `.env`, check that one variable equals one line

### Related Detailed Note

- `C:\ProgramData\Project_Test\问题\2026-06-21-机器人不回复-本地服务离线与-ngrok-回调断链.md`

## 2026-07-06 - Apparent 20-minute delay was actually retry plus hot reload

### Symptom

1. Two bot replies appeared about 20 minutes apart
2. The earlier reply said previous document context was missing
3. The later reply on almost the same wording succeeded in reading prior document context
4. This looked like one old task resumed late and suddenly became successful

### Confirmed Root Cause

1. These were different inbound messages with different `message_id` values, not one message delayed for 20 minutes
2. The earlier message arrived around `2026-07-06 22:40 +08:00`
3. The later retry arrived around `2026-07-06 22:57 +08:00`
4. Between the two messages, `document_agent.py` and `calendar_agent.py` were edited and hot reloaded
5. The first code version did not recognize `把刚才文档里的待办加到日历里` as a previous-document follow-up
6. The later code version expanded phrase matching and then handled the retried message differently

### Fix Used

1. Expanded previous-document follow-up detection in `DocumentAgent`
2. Expanded calendar write-intent phrase detection in `CalendarAgent`
3. Added clearer runtime evidence by logging Feishu reply API failure bodies in `app/services/feishu.py`

### Prevention

1. When behavior looks delayed, compare `message_id` first before assuming queue latency
2. During live debugging, note whether hot reload happened between two user messages
3. Separate three possibilities during diagnosis:
   - webhook did not arrive
   - business logic returned a different decision
   - reply API failed after business logic already succeeded

### Related Detailed Note

- `C:\ProgramData\Project_Test\问题\2026-07-06-看似20分钟延迟其实是重试加热更新.md`

## 2026-07-06 - Adding a new Feishu scope does not upgrade old user tokens automatically

### Symptom

1. Code has already requested the new calendar-create scope
2. Feishu permission console also looks correct
3. But the bot still cannot create events for an already-authorized user

### Confirmed Root Cause

1. The saved `user_access_token` only carries the scopes granted at the time it was issued
2. Changing `FEISHU_OAUTH_SCOPE` in `.env` does not retroactively upgrade old saved tokens
3. The user must go through OAuth again so Feishu can issue a token that includes the new scope

### Fix Used

1. Added calendar-create scope to runtime OAuth config
2. Added a runtime scope check before calling the create-event API
3. If write scope is missing, the bot now asks the user to re-authorize instead of failing deep inside the API call

### Prevention

1. When adding any new user-side Feishu capability, inspect the saved token scope before debugging business logic
2. Treat “permission added in console” and “existing token already carries that permission” as two different questions
3. Add explicit scope checks near the feature entry point, not only after the remote API rejects the request

### Related Detailed Note

- `C:\ProgramData\Project_Test\问题\2026-07-06-新增飞书写日历权限后旧-token-不会自动升级.md`
