# Project Rules

## Coding Rules

1. Do not reinvent the wheel. If a similar implementation already exists, understand it first and extend it instead of rewriting it blindly.
2. Use Chinese comments in code when comments are needed, and keep files in UTF-8.
3. The working environment is Windows.
4. Do not add dedicated tests or a README unless the user explicitly asks for them.
5. Do not put emoji in code.
6. For migrations, prefer copy-and-modify over full rewrites.
7. Do not design fallback paths or legacy compatibility layers. Remove the scenarios that require fallback instead of adding more fallback logic.
8. The solution does not need to be a compromise. Keep it clear, reasonable, and not over-optimized.

## Long-running Collaboration Memory

1. Before starting a new task, read `project_memory/CURRENT_STATE.md`, `project_memory/NEXT_STEPS.md`, `project_memory/WORKLOG.md`, and `project_memory/BUGS.md`.
2. If the task touches startup, debugging, Feishu console setup, ngrok, Git push, or local proxy settings, also read `project_memory/RUNBOOK.md`.
3. After any meaningful change, update the memory files so the repository state remains more trustworthy than chat memory.
4. If code, runtime behavior, and docs disagree, trust the latest code and verified runtime result, then update the docs immediately.

## Project Background

### Long-term Goal

Spend 1-2 months building a multi-agent Feishu meeting assistant that feels practical and production-minded in interviews.

### Target Shape

Simulate a Feishu meeting workflow with multiple agents:

```text
Orchestrator
  -> NoteTaker
  -> TaskExtractor

Shared State Layer
  -> Redis / message queue (later stage)
```

### Core Capabilities

1. Orchestrator: receive meeting audio or text stream and dispatch work to other agents.
2. NoteTaker: produce live notes, extract key points, and generate structured meeting summaries.
3. TaskExtractor: extract action items and create Feishu tasks or schedule items.

### Technical Depth

1. Streaming delivery for real-time meeting output.
2. Long-context handling for long meetings.
3. Agent-to-agent coordination in an MCP / AutoGen-like style.
4. Structured storage for meeting records and later retrieval.
5. Basic logging, tracing, and lightweight monitoring.

## Current Stage

The current stage is a clean single-service base:

1. Use FastAPI to receive Feishu event callbacks.
2. Parse incoming bot text messages.
3. Call DeepSeek to generate replies.
4. Send the reply back through the Feishu reply API.

## Current Boundaries

1. Only Feishu developer-server webhook mode is implemented.
2. Only callbacks without Encrypt Key are supported.
3. Only `im.message.receive_v1` text messages are handled.
4. Redis, message queues, WebSocket streaming, and multi-agent splitting are intentionally not introduced yet.
