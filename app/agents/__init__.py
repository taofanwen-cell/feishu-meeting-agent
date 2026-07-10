from dataclasses import dataclass, field
from typing import Any

from app.models.feishu import EventSenderId


VALID_AGENT_NAMES = {"chat", "document", "calendar"}


@dataclass(slots=True)
class ExecutionTask:
    """调度器准备执行的单个任务。"""

    agent_name: str
    goal: str
    reason: str = ""
    use_previous_result: bool = False


@dataclass(slots=True)
class OrchestratorPlan:
    """调度器产出的执行计划。"""

    intent: str
    tasks: list[ExecutionTask]
    reason: str = ""


@dataclass(slots=True)
class AgentRequest:
    """传给子 Agent 的标准输入。"""

    user_id: str
    user_text: str
    message_id: str
    chat_id: str
    sender_id: EventSenderId
    history: list[dict[str, Any]]
    current_intent: str | None
    session: dict[str, Any]
    prior_results: dict[str, Any]


@dataclass(slots=True)
class AgentResult:
    """子 Agent 的标准输出。"""

    agent_name: str
    success: bool
    reply_text: str
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

