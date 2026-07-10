import json
import logging
from typing import Any

from app.agents import AgentRequest, AgentResult
from app.core.settings import Settings
from app.services.deepseek import DeepSeekService
from app.services.document_parser import extract_text_from_uploaded_file
from app.services.feishu import (
    FeishuDocumentReference,
    FeishuMessageFileResource,
    FeishuMessageSnapshot,
    FeishuService,
    contains_legacy_feishu_doc_url,
    extract_feishu_document_reference,
    extract_message_file_resource,
    extract_message_text,
)


logger = logging.getLogger(__name__)

DOCUMENT_SUMMARY_KEYWORDS = ("总结", "摘要", "概括", "提炼", "梳理")
DOCUMENT_HINT_KEYWORDS = ("文档", "飞书文档", "wiki", "docx", "知识库")
UPLOADED_FILE_HINTS = (".pdf", ".docx", ".txt", ".md")
DOCUMENT_CONTEXT_KEYWORDS = (
    "刚才那个文档",
    "刚才的文档",
    "刚才文档",
    "上一个文档",
    "上个文档",
    "前面那个文档",
)
DOCUMENT_FOLLOW_UP_KEYWORDS = ("待办", "todo", "task", "任务", "行动项")


class DocumentAgent:
    """负责飞书文档读取和总结。"""

    STRUCTURED_SUMMARY_PROMPT = (
        "你是 DocumentAgent，负责把飞书文档内容提炼成结构化结果。"
        "你必须只输出 JSON 对象，不要输出 Markdown。"
        'JSON 结构固定为：{"title":"","summary":"","key_points":[],"todos":[],"risks":[]}.'
        "要求："
        "1. 全部使用中文；"
        "2. summary 用 2 到 4 句话概括；"
        "3. key_points、todos、risks 都是字符串数组；"
        "4. 如果原文没有相关内容，数组里只放一个“未提及”；"
        "5. 不要编造原文没有的信息。"
    )
    FOLLOW_UP_PROMPT = (
        "你是 DocumentAgent。"
        "现在没有新的原始文档内容，只有上一次文档总结后的结构化结果。"
        "请基于给定上下文回答当前问题。"
        "你必须只输出 JSON 对象，不要输出 Markdown。"
        'JSON 结构固定为：{"answer":"","todos":[],"key_points":[]}.'
        "如果上下文不足，请明确说“根据当前已保存结果无法确认”。"
    )

    def __init__(
        self,
        settings: Settings,
        feishu_service: FeishuService,
        deepseek_service: DeepSeekService,
    ) -> None:
        self._settings = settings
        self._feishu_service = feishu_service
        self._deepseek_service = deepseek_service

    @staticmethod
    def looks_like_document_request(user_text: str) -> bool:
        """判断用户是否在请求文档能力。"""

        if not user_text:
            return False

        has_summary_intent = any(keyword in user_text for keyword in DOCUMENT_SUMMARY_KEYWORDS)
        has_document_hint = any(keyword in user_text for keyword in DOCUMENT_HINT_KEYWORDS)
        has_uploaded_file_hint = any(hint in user_text.lower() for hint in UPLOADED_FILE_HINTS)
        has_doc_link_hint = "/docx/" in user_text or "/wiki/" in user_text or "/docs/" in user_text
        has_context_hint = any(keyword in user_text for keyword in DOCUMENT_CONTEXT_KEYWORDS)
        return (
            (has_summary_intent and has_document_hint)
            or has_doc_link_hint
            or has_context_hint
            or has_uploaded_file_hint
        )

    async def handle(self, request: AgentRequest) -> AgentResult:
        """处理文档总结与文档上下文问答。"""

        if contains_legacy_feishu_doc_url(request.user_text):
            return AgentResult(
                agent_name="document",
                success=False,
                reply_text="当前版本只支持新版 `/docx/` 或 `/wiki/` 飞书文档链接，暂不支持旧版 `/docs/` 链接。",
                error="legacy_doc_link_not_supported",
            )

        user_text = request.user_text
        document_reference = extract_feishu_document_reference(user_text)
        message_file_resource: FeishuMessageFileResource | None = None

        if document_reference is None and self.looks_like_document_request(user_text):
            resolved = await self._resolve_document_source_from_message(request.message_id)
            if resolved is not None:
                user_text, document_reference, message_file_resource = resolved

        if document_reference is not None:
            return await self._summarize_document(
                user_text=user_text,
                document_reference=document_reference,
            )

        if message_file_resource is not None:
            return await self._summarize_uploaded_file(
                user_text=user_text,
                message_id=request.message_id,
                file_resource=message_file_resource,
            )

        previous_document = request.prior_results.get("document")
        if (
            isinstance(previous_document, dict)
            and previous_document
            and self._looks_like_previous_document_follow_up(user_text)
        ):
            return await self._answer_from_previous_document(
                user_text=user_text,
                previous_document=previous_document,
            )

        return AgentResult(
            agent_name="document",
            success=False,
            reply_text=(
                "我这次没有识别到可读取的飞书文档。"
                "请直接发送飞书文档链接（`/docx/` 或 `/wiki/`），"
                "或者在聊天里上传 `.pdf` / `.docx` / `.txt` / `.md` 文件，"
                "或者明确说“刚才那个文档”，让我基于上一次结果继续处理。"
            ),
            error="document_reference_not_found",
        )

    async def _resolve_document_source_from_message(
        self,
        message_id: str,
    ) -> tuple[str, FeishuDocumentReference | None, FeishuMessageFileResource | None] | None:
        """从消息详情里重试提取文档链接或上传文件。"""

        try:
            snapshot = await self._feishu_service.get_message_snapshot(message_id)
        except Exception as exc:
            logger.warning("读取消息详情失败: message_id=%s error=%s", message_id, exc)
            return None

        detail_text = self._extract_text_from_snapshot(snapshot)
        if contains_legacy_feishu_doc_url(detail_text):
            raise RuntimeError(
                "当前版本只支持新版 `/docx/` 或 `/wiki/` 飞书文档链接，暂不支持旧版 `/docs/` 链接。"
            )

        document_reference = extract_feishu_document_reference(detail_text)
        message_file_resource = extract_message_file_resource(
            snapshot.message_type,
            snapshot.content,
        )
        if document_reference is None and message_file_resource is None:
            return None

        return detail_text, document_reference, message_file_resource

    async def _summarize_document(
        self,
        *,
        user_text: str,
        document_reference: FeishuDocumentReference,
    ) -> AgentResult:
        """读取飞书文档并输出结构化总结。"""

        document_title, document_content = await self._feishu_service.get_document_snapshot(
            document_reference
        )

        truncated_content = document_content[: self._settings.document_summary_max_chars]
        was_truncated = len(document_content) > len(truncated_content)
        user_request = user_text.replace(document_reference.url, " ").strip() or "请总结这个文档"

        payload = await self._deepseek_service.generate_json(
            messages=[
                {"role": "system", "content": self.STRUCTURED_SUMMARY_PROMPT},
                {
                    "role": "user",
                    "content": "\n\n".join(
                        [
                            f"用户要求：{user_request}",
                            f"文档标题：{document_title}",
                            "文档正文：",
                            truncated_content,
                        ]
                    ),
                },
            ]
        )

        structured_result = self._normalize_summary_payload(payload, document_title)
        structured_result["source_url"] = document_reference.url
        structured_result["source_kind"] = document_reference.kind
        structured_result["was_truncated"] = was_truncated
        reply_text = self._render_summary_reply(structured_result)

        return AgentResult(
            agent_name="document",
            success=True,
            reply_text=reply_text,
            data=structured_result,
        )

    async def _summarize_uploaded_file(
        self,
        *,
        user_text: str,
        message_id: str,
        file_resource: FeishuMessageFileResource,
    ) -> AgentResult:
        """下载并总结聊天里上传的文件。"""

        file_bytes = await self._feishu_service.download_message_file(
            message_id=message_id,
            file_key=file_resource.file_key,
        )
        document_title, document_content = extract_text_from_uploaded_file(
            file_resource.file_name,
            file_bytes,
        )

        truncated_content = document_content[: self._settings.document_summary_max_chars]
        was_truncated = len(document_content) > len(truncated_content)
        user_request = (
            user_text.replace(file_resource.file_name, " ").strip()
            or "请总结这个上传文件"
        )

        payload = await self._deepseek_service.generate_json(
            messages=[
                {"role": "system", "content": self.STRUCTURED_SUMMARY_PROMPT},
                {
                    "role": "user",
                    "content": "\n\n".join(
                        [
                            f"用户要求：{user_request}",
                            f"文档标题：{document_title}",
                            "文档正文：",
                            truncated_content,
                        ]
                    ),
                },
            ]
        )

        structured_result = self._normalize_summary_payload(payload, document_title)
        structured_result["source_file_name"] = file_resource.file_name
        structured_result["source_file_key"] = file_resource.file_key
        structured_result["source_kind"] = "message_file"
        structured_result["was_truncated"] = was_truncated
        reply_text = self._render_summary_reply(structured_result)

        return AgentResult(
            agent_name="document",
            success=True,
            reply_text=reply_text,
            data=structured_result,
        )

    async def _answer_from_previous_document(
        self,
        *,
        user_text: str,
        previous_document: dict[str, Any],
    ) -> AgentResult:
        """基于上一次文档结果回答追问。"""

        if "待办" in user_text or "todo" in user_text.lower():
            todos = self._normalize_text_list(previous_document.get("todos"))
            title = str(previous_document.get("title") or "上一次文档").strip()
            reply_text = self._render_follow_up_todos(title, todos)
            return AgentResult(
                agent_name="document",
                success=True,
                reply_text=reply_text,
                data={
                    **previous_document,
                    "selected_todos": todos,
                    "follow_up_question": user_text,
                },
            )

        payload = await self._deepseek_service.generate_json(
            messages=[
                {"role": "system", "content": self.FOLLOW_UP_PROMPT},
                {
                    "role": "user",
                    "content": "\n\n".join(
                        [
                            f"当前问题：{user_text}",
                            "已保存的文档结果：",
                            json.dumps(previous_document, ensure_ascii=False, indent=2),
                        ]
                    ),
                },
            ]
        )

        answer = str(payload.get("answer") or "").strip() or "根据当前已保存结果无法确认。"
        todos = self._normalize_text_list(payload.get("todos"))
        key_points = self._normalize_text_list(payload.get("key_points"))

        return AgentResult(
            agent_name="document",
            success=True,
            reply_text=answer,
            data={
                **previous_document,
                "answer": answer,
                "selected_todos": todos,
                "selected_key_points": key_points,
                "follow_up_question": user_text,
            },
        )

    def _extract_text_from_snapshot(self, snapshot: FeishuMessageSnapshot) -> str:
        """从消息详情里提取纯文本。"""

        return extract_message_text(
            snapshot.message_type,
            snapshot.content,
            snapshot.mentions,
        )

    def _mentions_previous_document(self, user_text: str) -> bool:
        """判断是否在引用前文的文档结果。"""

        return any(keyword in user_text for keyword in DOCUMENT_CONTEXT_KEYWORDS)

    def _looks_like_previous_document_follow_up(self, user_text: str) -> bool:
        """判断是否像是在跟进上一次文档结果。"""

        if self._mentions_previous_document(user_text):
            return True

        normalized_text = "".join(user_text.split()).lower()
        if not normalized_text:
            return False

        has_document_hint = "文档" in normalized_text
        has_follow_up_hint = any(keyword in normalized_text for keyword in DOCUMENT_FOLLOW_UP_KEYWORDS)
        has_recent_ref = any(keyword in normalized_text for keyword in ("刚才", "上个", "上一个", "前面"))
        return (has_document_hint and has_follow_up_hint) or (has_document_hint and has_recent_ref)

    def _normalize_summary_payload(
        self,
        payload: dict[str, Any],
        default_title: str,
    ) -> dict[str, Any]:
        """校正模型输出的结构。"""

        return {
            "title": str(payload.get("title") or default_title).strip() or default_title,
            "summary": str(payload.get("summary") or "未提及").strip() or "未提及",
            "key_points": self._normalize_text_list(payload.get("key_points")),
            "todos": self._normalize_text_list(payload.get("todos")),
            "risks": self._normalize_text_list(payload.get("risks")),
        }

    def _normalize_text_list(self, value: Any) -> list[str]:
        """把模型返回值稳妥收敛成字符串数组。"""

        if isinstance(value, list):
            items = [str(item).strip() for item in value if str(item).strip()]
            return items or ["未提及"]

        text = str(value or "").strip()
        return [text] if text else ["未提及"]

    def _render_summary_reply(self, summary: dict[str, Any]) -> str:
        """把结构化文档结果渲染成最终回复。"""

        lines = [
            f"《{summary['title']}》总结如下：",
            "",
            f"核心结论：{summary['summary']}",
            "",
            "关键要点：",
            *[f"{index}. {item}" for index, item in enumerate(summary["key_points"], start=1)],
            "",
            "关键待办：",
            *[f"{index}. {item}" for index, item in enumerate(summary["todos"], start=1)],
            "",
            "风险 / 待确认：",
            *[f"{index}. {item}" for index, item in enumerate(summary["risks"], start=1)],
        ]

        if summary.get("was_truncated"):
            lines.extend(
                [
                    "",
                    f"说明：文档内容较长，本次基于前 {self._settings.document_summary_max_chars} 个字符生成总结。",
                ]
            )

        return "\n".join(lines)

    def _render_follow_up_todos(self, title: str, todos: list[str]) -> str:
        """渲染“刚才那个文档里的待办”这类追问。"""

        if todos == ["未提及"]:
            return f"《{title}》里没有明确提到可执行待办。"

        lines = [f"《{title}》里提到的待办如下："]
        lines.extend(f"{index}. {item}" for index, item in enumerate(todos, start=1))
        return "\n".join(lines)
