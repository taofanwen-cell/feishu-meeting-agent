import json
from typing import Any

from app.agents import AgentRequest, AgentResult
from app.core.settings import Settings
from app.services.deepseek import DeepSeekService


class ChatAgent:
    """负责普通聊天与兜底解释。"""

    SYSTEM_PROMPT = (
        "你是 ChatAgent，只负责普通对话、解释和兜底答复。"
        "请直接、准确、简洁地用中文回复。"
        "如果当前系统能力还不支持某件事，要明确说明现状，不要假装已经完成。"
    )

    def __init__(self, settings: Settings, deepseek_service: DeepSeekService) -> None:
        self._settings = settings
        self._deepseek_service = deepseek_service

    async def handle(self, request: AgentRequest) -> AgentResult:
        """处理普通聊天请求。"""

        context_blocks = self._build_context_blocks(request.prior_results)
        reply_text = await self._deepseek_service.generate_reply(
            user_text=request.user_text,
            history=request.history,
            system_prompt=self.SYSTEM_PROMPT,
            context_blocks=context_blocks,
        )
        return AgentResult(
            agent_name="chat",
            success=True,
            reply_text=reply_text,
            data={
                "mode": "chat",
                "reply_text": reply_text,
            },
        )

    def _build_context_blocks(self, prior_results: dict[str, Any]) -> list[str]:
        """把最近可复用的结果压缩成聊天上下文。"""

        context_blocks: list[str] = []

        document_result = prior_results.get("document")
        if isinstance(document_result, dict) and document_result:
            snapshot = {
                "title": document_result.get("title"),
                "summary": document_result.get("summary"),
                "todos": document_result.get("todos"),
            }
            context_blocks.append(
                "最近一次文档结果：\n"
                + json.dumps(snapshot, ensure_ascii=False, indent=2)
            )

        calendar_result = prior_results.get("calendar")
        if isinstance(calendar_result, dict) and calendar_result:
            snapshot = {
                "date": calendar_result.get("date"),
                "owner_name": calendar_result.get("owner_name"),
                "events": calendar_result.get("events"),
            }
            context_blocks.append(
                "最近一次日历结果：\n"
                + json.dumps(snapshot, ensure_ascii=False, indent=2)
            )

        return context_blocks

