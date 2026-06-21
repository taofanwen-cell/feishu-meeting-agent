# Runbook

## Start Locally

Run from the project root:

```powershell
cd C:\ProgramData\Project_Test\feishu_agent
.\start.ps1
```

The script will:

1. create `.venv`
2. install or update dependencies
3. start `uvicorn app.main:app --reload`

## Health Check

```powershell
Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/health
```

Expected response:

```json
{"status":"ok"}
```

## Expose the Local Service with ngrok

```powershell
ngrok http 8000
```

Then use this shape in Feishu:

```text
https://your-ngrok-domain/webhook/feishu/event
```

Important note:

1. If the ngrok domain changes, update Feishu console immediately.
2. A browser warning page on the ngrok root does not automatically mean the webhook is broken.

## Minimum Feishu Console Setup

### App Credentials

- `App ID` and `App Secret` come from the Feishu developer console credentials page.
- `AgentTest_1` is the bot display name, not the real `App ID`.

### Event Setup

Use:

- `Event Subscriptions`
- `Send events to developer server`

Do not mix this path with:

- `Callback configuration`

### Event URL

Set the event URL to:

```text
https://your-ngrok-domain/webhook/feishu/event
```

### Verification Token

- The token in Feishu console must exactly match `FEISHU_VERIFICATION_TOKEN` in `.env`.

### Encrypt Key

- This project does not support Encrypt Key right now.
- If Encrypt Key is enabled in Feishu, the project will reject the request.

### Required Event

At minimum, subscribe to:

- `im.message.receive_v1`

## Additional Setup for User OAuth Calendar Query

The new personal-calendar flow uses `user_access_token`, not `tenant_access_token`.

Current local config fields:

```text
APP_PUBLIC_BASE_URL=https://your-ngrok-domain.ngrok-free.dev
FEISHU_OAUTH_REDIRECT_URI=
FEISHU_OAUTH_REDIRECT_PATH=/auth/feishu/callback
FEISHU_OAUTH_SCOPE=offline_access auth:user.id:read user_profile calendar:calendar:readonly calendar:calendar.event:read
USER_TOKEN_STORE_PATH=runtime_data/user_tokens.json
```

Recommended setup:

1. Set `APP_PUBLIC_BASE_URL` to the current ngrok public domain.
2. If you want to use a fully explicit callback, set `FEISHU_OAUTH_REDIRECT_URI`; otherwise the code will derive:
   - `{APP_PUBLIC_BASE_URL}/auth/feishu/callback`
3. In Feishu developer console, configure the same callback URL in the app’s OAuth redirect / callback configuration.
4. Make sure the app permissions and the OAuth scope align with:
   - `offline_access`
   - `auth:user.id:read`
   - `user_profile`
   - `calendar:calendar:readonly`
   - `calendar:calendar.event:read`

Important limitation:

1. If the callback URL configured in Feishu does not exactly match the URL used at runtime, OAuth code exchange will fail.
2. If ngrok changes, you must update both:
   - Feishu event subscription URL
   - Feishu OAuth callback URL

## Additional Setup for Document Summary

To let the bot read Feishu documents, the app must have the right API scopes and the target document must also grant document-level access.

Recommended scopes for the current implementation:

- `docx:document:readonly`
- `wiki:node:read`
- `im:message:readonly`
- `im:message.group_msg`

Current implementation scope:

1. direct `/docx/` links are supported
2. `wiki` links are supported only when the node resolves to a `docx` document
3. legacy `/docs/` links are intentionally not supported

## Group Behavior

The bot appears as a group bot, not a normal group member. That is expected.

Verification path:

1. add the bot to a group
2. `@AgentTest_1` in the group
3. if the bot replies, the current chain is working

## Common Debug Paths

### The bot does not reply

Check in this order:

1. the local service is still running
2. `http://127.0.0.1:8000/health` still works
3. ngrok is still online
4. Feishu still points to the current ngrok URL
5. the verification token matches `.env`
6. Encrypt Key is still off
7. `im.message.receive_v1` is really subscribed
8. each variable in `.env` is still on its own line

### The bot cannot query my personal calendar

Check in this order:

1. whether the user has already clicked the OAuth authorization link
2. whether Feishu OAuth callback URL is configured and matches the current runtime URL
3. whether the app scopes and OAuth scopes include user identity and calendar read permissions
4. whether `runtime_data/user_tokens.json` has a saved authorization record
5. whether the saved record can still refresh successfully

### The bot replies normally but does not summarize the document

Check in this order:

1. whether the message really contains a direct Feishu document link
2. whether the message is a rich text or card-like message that requires message-detail lookup
3. whether the app has `im:message:readonly` and `im:message.group_msg`
4. whether the app has `docx:document:readonly`
5. whether the app has `wiki:node:read` when using a wiki link
6. whether the document itself has been shared to the app or bot

### GitHub push fails

On this machine, GitHub push worked through local proxy `127.0.0.1:7897`.

One-shot push example:

```powershell
git -c http.proxy=http://127.0.0.1:7897 -c https.proxy=http://127.0.0.1:7897 push -u origin main
```

If you want local repository proxy config:

```powershell
git config --local http.proxy http://127.0.0.1:7897
git config --local https.proxy http://127.0.0.1:7897
```

## How to Test User OAuth Calendar Query

1. make sure `APP_PUBLIC_BASE_URL` points to the current ngrok domain
2. make sure Feishu console has the same OAuth callback URL
3. send one of these messages in the Feishu group:
   - `我今天有什么会议`
   - `我明天有会议吗`
4. the bot should return an authorization link if the user has not authorized yet
5. click the authorization link and complete the OAuth flow
6. after the browser shows “授权成功”, go back to the Feishu group and send the same calendar query again

## How to Test Document Summary

1. make sure the app scopes above are enabled in Feishu developer console
2. make sure the target document is a supported `docx` document or a wiki node that points to `docx`
3. make sure the document has been shared in a way that lets the app read it
4. send one of these messages in the Feishu group:
   - `总结这个文档 https://xxx.feishu.cn/docx/xxxxxxxx`
   - `请帮我提炼待办 https://xxx.feishu.cn/wiki/xxxxxxxx`
   - `总结一下这个文档 [测试文档1](https://xxx.feishu.cn/docx/xxxxxxxx)`
5. confirm the bot replies with the document title and summary result
