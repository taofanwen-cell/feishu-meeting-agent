# Worklog

## Logging Convention

1. Put newer entries near the top.
2. Only record work that was actually completed or verified.
3. If an old conclusion becomes wrong later, add a new note instead of silently rewriting history.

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
