import json
import logging
from typing import Any

from app.agents import (
    AgentRequest,
    AgentResult,
    ExecutionTask,
    OrchestratorPlan,
    VALID_AGENT_NAMES,
)
from app.agents.calendar_agent import CalendarAgent
from app.agents.document_agent import DocumentAgent
from app.core.settings import Settings
from app.models.feishu import EventSenderId
from app.services.deepseek import DeepSeekService
from app.services.feishu import contains_legacy_feishu_doc_url, extract_feishu_document_reference
from app.services.state_manager import StateManager


logger = logging.getLogger(__name__)


class Orchestrator:
    """多 Agent 调度层。"""

    PLANNER_PROMPT = (
        "你是飞书多 Agent 调度器。"
        "系统里只有 3 个子 Agent：chat、document、calendar。"
        "分工规则："
        "1. chat 负责普通聊天、解释、闲聊、泛化问题；"
        "2. document 负责飞书文档链接解析、文档总结、以及“刚才那个文档”这类文档上下文问题；"
        "3. calendar 负责会议 / 日程 / 安排查询，以及任何和“日历提醒、加入日历”相关的请求；"
        "4. 一条消息里如果有多个目标，intent 必须是 mixed，并按执行顺序输出 tasks；"
        "5. 如果用户只说“明天呢”“后天呢”，但最近意图是 calendar，也判定为 calendar；"
        "6. 只输出 JSON，不要输出 Markdown。"
        'JSON 结构固定为：{"intent":"chat|document|calendar|mixed","reason":"","tasks":[{"agent":"chat|document|calendar","goal":"","reason":"","use_previous_result":true}]}。'
    )
    FINAL_REPLY_PROMPT = (
        "你是飞书多 Agent 的结果整合器。"
        "请根据各个子 Agent 的结构化结果，输出一段最终给用户看的中文回复。"
        "要求："
        "1. 简洁；"
        "2. 如果部分任务失败，要明确指出哪些成功、哪些失败；"
        "3. 不要编造任何未完成的动作；"
        "4. 不要输出 JSON。"
    )

    def __init__(
        self,
        settings: Settings,
        deepseek_service: DeepSeekService,
        state_manager: StateManager,
        *,
        chat_agent: Any,
        document_agent: DocumentAgent,
        calendar_agent: CalendarAgent,
    ) -> None:
        self._settings = settings
        self._deepseek_service = deepseek_service
        self._state_manager = state_manager
        self._chat_agent = chat_agent
        self._document_agent = document_agent
        self._calendar_agent = calendar_agent
        self._agents = {
            "chat": chat_agent,
            "document": document_agent,
            "calendar": calendar_agent,
        }

    async def handle_message(
        self,
        *,
        user_id: str,
        sender_id: EventSenderId,
        chat_id: str,
        message_id: str,
        user_text: str,
    ) -> str:
        """调度一次完整的消息处理。"""

        history = await self._state_manager.get_history(user_id, limit=self._settings.orchestrator_history_limit)
        current_intent = await self._state_manager.get_intent(user_id)
        session = await self._state_manager.get_session(user_id)
        prior_results = await self._state_manager.get_agent_results(
            user_id,
            agent_names=("document", "calendar", "chat"),
        )

        plan = await self._plan(
            user_text=user_text,
            history=history,
            current_intent=current_intent,
            prior_results=prior_results,
        )
        await self._state_manager.set_intent(user_id, plan.intent)
        await self._state_manager.set_session(
            user_id,
            {
                **session,
                "current_intent": plan.intent,
                "last_chat_id": chat_id,
                "last_message_id": message_id,
                "last_plan_reason": plan.reason,
                "last_agents": [task.agent_name for task in plan.tasks],
            },
        )

        request = AgentRequest(
            user_id=user_id,
            user_text=user_text,
            message_id=message_id,
            chat_id=chat_id,
            sender_id=sender_id,
            history=history,
            current_intent=current_intent,
            session=session,
            prior_results=dict(prior_results),
        )

        results: list[AgentResult] = []
        for task in plan.tasks:
            agent = self._agents[task.agent_name]
            current_request = AgentRequest(
                user_id=request.user_id,
                user_text=request.user_text,
                message_id=request.message_id,
                chat_id=request.chat_id,
                sender_id=request.sender_id,
                history=request.history,
                current_intent=plan.intent if task.agent_name == "calendar" else request.current_intent,
                session=request.session,
                prior_results=dict(request.prior_results),
            )

            try:
                result = await agent.handle(current_request)
            except Exception as exc:
                logger.exception("子 Agent 执行失败: agent=%s error=%s", task.agent_name, exc)
                result = AgentResult(
                    agent_name=task.agent_name,
                    success=False,
                    reply_text=f"{task.agent_name} Agent 执行失败：{exc}",
                    error=str(exc),
                )

            results.append(result)
            if result.data:
                request.prior_results[result.agent_name] = result.data
                await self._state_manager.set_agent_result(user_id, result.agent_name, result.data)

        final_reply = await self._format_final_reply(
            user_text=user_text,
            plan=plan,
            results=results,
        )

        await self._state_manager.append_history(
            user_id,
            role="user",
            content=user_text,
            metadata={"intent": plan.intent},
        )
        await self._state_manager.append_history(
            user_id,
            role="assistant",
            content=final_reply,
            metadata={
                "intent": plan.intent,
                "agents": [result.agent_name for result in results],
            },
        )
        await self._state_manager.set_session(
            user_id,
            {
                **session,
                "current_intent": plan.intent,
                "last_chat_id": chat_id,
                "last_message_id": message_id,
                "last_plan_reason": plan.reason,
                "last_agents": [task.agent_name for task in plan.tasks],
                "last_result_status": {
                    result.agent_name: result.success
                    for result in results
                },
            },
        )
        return final_reply

    async def _plan(
        self,
        *,
        user_text: str,
        history: list[dict[str, Any]],
        current_intent: str | None,
        prior_results: dict[str, Any],
    ) -> OrchestratorPlan:
        """做意图识别与任务拆分。"""

        signals = self._build_signals(
            user_text=user_text,
            current_intent=current_intent,
            prior_results=prior_results,
        )
        history_summary = history[-4:]

        try:
            payload = await self._deepseek_service.generate_json(
                messages=[
                    {"role": "system", "content": self.PLANNER_PROMPT},
                    {
                        "role": "user",
                        "content": "\n\n".join(
                            [
                                f"用户消息：{user_text}",
                                f"最近意图：{current_intent or '无'}",
                                "最近历史：",
                                json.dumps(history_summary, ensure_ascii=False, indent=2),
                                "直接信号：",
                                json.dumps(signals, ensure_ascii=False, indent=2),
                            ]
                        ),
                    },
                ]
            )
            return self._normalize_plan(payload, signals)
        except Exception as exc:
            logger.warning("调度计划生成失败，转为规则降级: %s", exc)
            return self._plan_from_signals(signals)

    def _build_signals(
        self,
        *,
        user_text: str,
        current_intent: str | None,
        prior_results: dict[str, Any],
    ) -> dict[str, Any]:
        """汇总可直接判断的业务信号。"""

        return {
            "has_document_link": extract_feishu_document_reference(user_text) is not None,
            "has_legacy_document_link": contains_legacy_feishu_doc_url(user_text),
            "looks_like_document": self._document_agent.looks_like_document_request(user_text),
            "looks_like_calendar": self._calendar_agent.looks_like_calendar_request(
                user_text,
                current_intent,
            ),
            "looks_like_calendar_write": self._calendar_agent.looks_like_write_request(user_text),
            "has_previous_document_result": bool(prior_results.get("document")),
            "has_previous_calendar_result": bool(prior_results.get("calendar")),
        }

    def _normalize_plan(
        self,
        payload: dict[str, Any],
        signals: dict[str, Any],
    ) -> OrchestratorPlan:
        """校正模型输出的执行计划。"""

        raw_intent = str(payload.get("intent") or "").strip().lower()
        raw_tasks = payload.get("tasks")
        reason = str(payload.get("reason") or "").strip()

        tasks: list[ExecutionTask] = []
        if isinstance(raw_tasks, list):
            for item in raw_tasks:
                if not isinstance(item, dict):
                    continue
                agent_name = str(item.get("agent") or "").strip().lower()
                if agent_name not in VALID_AGENT_NAMES:
                    continue
                tasks.append(
                    ExecutionTask(
                        agent_name=agent_name,
                        goal=str(item.get("goal") or "").strip() or "处理当前请求",
                        reason=str(item.get("reason") or "").strip(),
                        use_previous_result=bool(item.get("use_previous_result")),
                    )
                )

        tasks = self._guardrail_tasks(tasks, signals)
        if not tasks:
            raise RuntimeError("调度计划里没有有效任务。")

        intent = raw_intent if raw_intent in {"chat", "document", "calendar", "mixed"} else ""
        if not intent:
            intent = "mixed" if len(tasks) > 1 else tasks[0].agent_name
        if len(tasks) > 1:
            intent = "mixed"

        return OrchestratorPlan(intent=intent, tasks=tasks, reason=reason or "根据当前消息和上下文生成")

    def _guardrail_tasks(
        self,
        tasks: list[ExecutionTask],
        signals: dict[str, Any],
    ) -> list[ExecutionTask]:
        """给模型计划补一层业务护栏，避免明显漏路由。"""

        ordered_names = [task.agent_name for task in tasks]

        if signals["has_document_link"] or signals["looks_like_document"]:
            if "document" not in ordered_names:
                tasks.insert(
                    0,
                    ExecutionTask(
                        agent_name="document",
                        goal="读取并总结文档",
                        reason="消息里出现了文档信号",
                        use_previous_result=signals["has_previous_document_result"],
                    ),
                )
                ordered_names.insert(0, "document")

        if signals["looks_like_calendar"]:
            if "calendar" not in ordered_names:
                tasks.append(
                    ExecutionTask(
                        agent_name="calendar",
                        goal="读取或解释日历相关请求",
                        reason="消息里出现了日历信号",
                        use_previous_result=signals["has_previous_document_result"],
                    )
                )
                ordered_names.append("calendar")

        if not tasks:
            tasks.append(
                ExecutionTask(
                    agent_name="chat",
                    goal="处理普通聊天",
                    reason="没有识别到文档或日历信号",
                    use_previous_result=False,
                )
            )

        deduplicated: list[ExecutionTask] = []
        seen = set()
        for task in tasks:
            if task.agent_name in seen:
                continue
            deduplicated.append(task)
            seen.add(task.agent_name)
        return deduplicated

    def _plan_from_signals(self, signals: dict[str, Any]) -> OrchestratorPlan:
        """在意图识别失败时，用稳定规则兜住核心路径。"""

        tasks = self._guardrail_tasks([], signals)
        intent = "mixed" if len(tasks) > 1 else tasks[0].agent_name
        return OrchestratorPlan(intent=intent, tasks=tasks, reason="模型计划失败，采用规则降级")

    async def _format_final_reply(
        self,
        *,
        user_text: str,
        plan: OrchestratorPlan,
        results: list[AgentResult],
    ) -> str:
        """汇总多个子 Agent 的结果。"""

        if len(results) == 1:
            return results[0].reply_text

        serialized_results = [
            {
                "agent_name": result.agent_name,
                "success": result.success,
                "reply_text": result.reply_text,
                "data": result.data,
                "error": result.error,
            }
            for result in results
        ]

        try:
            return await self._deepseek_service.chat(
                [
                    {"role": "system", "content": self.FINAL_REPLY_PROMPT},
                    {
                        "role": "user",
                        "content": "\n\n".join(
                            [
                                f"原始用户消息：{user_text}",
                                f"调度意图：{plan.intent}",
                                "子 Agent 结果：",
                                json.dumps(serialized_results, ensure_ascii=False, indent=2),
                            ]
                        ),
                    },
                ]
            )
        except Exception as exc:
            logger.warning("结果聚合失败，改用本地拼接: %s", exc)
            return self._format_final_reply_locally(results)

    def _format_final_reply_locally(self, results: list[AgentResult]) -> str:
        """当 LLM 聚合失败时，本地拼接一个可读回复。"""

        lines: list[str] = []
        for result in results:
            label = {
                "document": "文档结果",
                "calendar": "日历结果",
                "chat": "聊天结果",
            }.get(result.agent_name, result.agent_name)
            prefix = label if result.success else f"{label}（未完全成功）"
            lines.append(f"{prefix}：")
            lines.append(result.reply_text)
            lines.append("")

        return "\n".join(lines).strip()

