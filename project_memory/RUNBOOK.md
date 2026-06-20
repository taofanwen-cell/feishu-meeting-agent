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

If document reading fails even though the app scopes are enabled, check document-level access:

1. the document may need to be shared to the app or bot as a collaborator
2. for wiki content, the app or bot may need wiki member access or document collaborator access

The official Feishu docs distinguish between:

1. app permission: whether the app can call the API at all
2. document permission: whether the app is allowed to access that specific document
3. message permission: whether the app can query the original group message content by `message_id`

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
8. the incoming message type is expected

### The bot replies normally but does not summarize the document

Check in this order:

1. whether the message really contains a direct Feishu document link
2. whether the message is a rich text or card-like message that requires message-detail lookup
3. whether the app has `im:message:readonly` and `im:message.group_msg`
4. whether the app has `docx:document:readonly`
5. whether the app has `wiki:node:read` when using a wiki link
6. whether the document itself has been shared to the app or bot

### SDK worked yesterday but webhook does not work today

Usually this means the mode changed:

1. yesterday may have been SDK long connection mode
2. today may be FastAPI webhook plus ngrok mode
3. do not mix both modes on the same main path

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

## How to Test Document Summary

1. make sure the app scopes above are enabled in Feishu developer console
2. make sure the target document is a supported `docx` document or a wiki node that points to `docx`
3. make sure the document has been shared in a way that lets the app read it
4. send one of these messages in the Feishu group:
   - `总结这个文档 https://xxx.feishu.cn/docx/xxxxxxxx`
   - `请帮我提炼待办 https://xxx.feishu.cn/wiki/xxxxxxxx`
   - `总结一下这个文档 [测试文档1](https://xxx.feishu.cn/docx/xxxxxxxx)`
5. confirm the bot replies with the document title and summary result
