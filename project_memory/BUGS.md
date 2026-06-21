# Bugs

## Usage Rule

1. Put newer bug entries near the top.
2. Record symptom, root cause, fix, and prevention.
3. If a bug was only suspected but not confirmed, mark it clearly.
4. If a conclusion changes later, add a new note instead of silently rewriting history.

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
