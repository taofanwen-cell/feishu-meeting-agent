import re
from dataclasses import dataclass
from datetime import datetime, time as clock_time, timedelta, timezone
from typing import Any

from app.agents import AgentRequest, AgentResult
from app.core.settings import Settings
from app.services.feishu import FeishuCalendar, FeishuCalendarEvent, FeishuService
from app.services.user_tokens import UserTokenService


SCHEDULE_KEYWORDS = ("会议", "日程", "安排", "有会", "空闲", "行程")
DATE_OFFSET_BY_TEXT = {
    "今天": 0,
    "今日": 0,
    "明天": 1,
    "后天": 2,
    "大后天": 3,
}
CALENDAR_WRITE_KEYWORDS = (
    "提醒",
    "加入日历",
    "创建日程",
    "新建日程",
    "写入日历",
    "添加到日历",
    "加到日历",
    "加到日历里",
    "放到日历",
)
CALENDAR_WRITE_SCOPE_CANDIDATES = (
    "calendar:calendar.event:create",
    "calendar:calendar.event:write",
)
CALENDAR_WRITE_DEFAULT_DAY_OFFSET = 1
CALENDAR_WRITE_START_HOUR = 9
CALENDAR_WRITE_DURATION_MINUTES = 30
WRITE_FILLER_PHRASES = (
    "帮我",
    "请",
    "麻烦",
    "记得",
    "记一下",
    "提醒我",
    "给我",
    "我",
    "把",
)
GENERIC_WRITE_ITEMS = {"待办", "任务", "提醒", "事项", "日程", "会议", "安排"}


@dataclass(frozen=True, slots=True)
class CalendarQueryIntent:
    """日历查询意图。"""

    day_offset: int | None
    needs_clarification: bool


@dataclass(frozen=True, slots=True)
class PendingCalendarEvent:
    """准备写入飞书日历的事件。"""

    summary: str
    description: str
    start_at: datetime
    end_at: datetime


class CalendarAgent:
    """负责飞书日历查询与事件写入。"""

    def __init__(
        self,
        settings: Settings,
        feishu_service: FeishuService,
        user_token_service: UserTokenService,
    ) -> None:
        self._settings = settings
        self._feishu_service = feishu_service
        self._user_token_service = user_token_service

    @staticmethod
    def looks_like_calendar_request(user_text: str, current_intent: str | None) -> bool:
        """判断文本是否应该落到日历 Agent。"""

        if not user_text:
            return False

        normalized_text = "".join(user_text.split())
        if not normalized_text:
            return False

        has_schedule_keyword = any(keyword in normalized_text for keyword in SCHEDULE_KEYWORDS)
        has_relative_date = any(date_text in normalized_text for date_text in DATE_OFFSET_BY_TEXT)
        has_write_keyword = any(keyword in normalized_text for keyword in CALENDAR_WRITE_KEYWORDS)
        is_follow_up = current_intent == "calendar" and has_relative_date
        return has_schedule_keyword or has_write_keyword or is_follow_up

    @staticmethod
    def looks_like_write_request(user_text: str) -> bool:
        """判断用户是否在要求写入日历。"""

        normalized_text = "".join(user_text.split())
        return any(keyword in normalized_text for keyword in CALENDAR_WRITE_KEYWORDS)

    async def handle(self, request: AgentRequest) -> AgentResult:
        """处理日历查询或事件写入。"""

        if self.looks_like_write_request(request.user_text):
            return await self._handle_write_request(request)

        calendar_intent = self._resolve_calendar_intent(
            user_text=request.user_text,
            current_intent=request.current_intent,
        )
        if calendar_intent is None:
            return AgentResult(
                agent_name="calendar",
                success=False,
                reply_text="我没有识别出明确的日历查询目标，你可以直接说“我今天有什么会议”或“我明天有会议吗”。",
                error="calendar_intent_not_found",
            )

        if calendar_intent.needs_clarification:
            return AgentResult(
                agent_name="calendar",
                success=True,
                reply_text="你想查哪一天的会议？可以直接说“今天”“明天”或“后天”。",
                data={"awaiting_clarification": True},
            )

        user_record = await self._user_token_service.get_valid_record_for_sender(request.sender_id)
        if user_record is None:
            return AgentResult(
                agent_name="calendar",
                success=False,
                reply_text=self._build_calendar_authorization_reply(
                    sender_open_id=request.sender_id.open_id,
                    chat_id=request.chat_id,
                    purpose="查询你自己的飞书日历",
                    follow_up_hint="授权成功后，再回到飞书里重新发送“我今天有什么会议”或“我明天有会议吗”。",
                ),
                error="calendar_authorization_required",
            )

        target_calendar = await self._feishu_service.get_user_target_calendar(user_record.access_token)
        day_start, day_end, display_tz = self._get_day_time_range(calendar_intent.day_offset or 0)
        events = await self._feishu_service.list_user_calendar_events(
            user_access_token=user_record.access_token,
            calendar_id=target_calendar.calendar_id,
            start_time=int(day_start.timestamp()),
            end_time=int(day_end.timestamp()),
        )
        active_events = [event for event in events if event.status != "cancelled"]

        reply_text = self._build_schedule_reply(
            calendar=target_calendar,
            events=active_events,
            day_start=day_start,
            display_tz=display_tz,
            owner_name=user_record.name,
        )
        return AgentResult(
            agent_name="calendar",
            success=True,
            reply_text=reply_text,
            data={
                "mode": "read",
                "date": day_start.strftime("%Y-%m-%d"),
                "calendar_id": target_calendar.calendar_id,
                "calendar_name": target_calendar.summary,
                "owner_name": user_record.name,
                "events": [self._event_to_payload(event, display_tz) for event in active_events],
            },
        )

    async def _handle_write_request(self, request: AgentRequest) -> AgentResult:
        """把待办或自然语言事项写入飞书日历。"""

        user_record = await self._user_token_service.get_valid_record_for_sender(request.sender_id)
        if user_record is None:
            return AgentResult(
                agent_name="calendar",
                success=False,
                reply_text=self._build_calendar_authorization_reply(
                    sender_open_id=request.sender_id.open_id,
                    chat_id=request.chat_id,
                    purpose="把待办写入你自己的飞书日历",
                    follow_up_hint="授权成功后，再回到飞书里重新发送“把刚才文档里的待办加到日历里”。",
                ),
                error="calendar_authorization_required",
            )

        if not self._user_token_service.has_any_scope(
            user_record,
            CALENDAR_WRITE_SCOPE_CANDIDATES,
        ):
            return AgentResult(
                agent_name="calendar",
                success=False,
                reply_text=self._build_calendar_write_scope_reply(
                    sender_open_id=request.sender_id.open_id,
                    chat_id=request.chat_id,
                ),
                error="calendar_write_scope_missing",
                data={
                    "mode": "write",
                    "missing_scopes": list(CALENDAR_WRITE_SCOPE_CANDIDATES),
                },
            )

        source_document = request.prior_results.get("document")
        todos, source_title = self._collect_write_items(
            user_text=request.user_text,
            document_result=source_document,
        )
        if not todos:
            return self._build_write_source_missing_reply(
                user_text=request.user_text,
                source_title=source_title,
            )

        target_calendar = await self._feishu_service.get_user_target_calendar(user_record.access_token)
        requested_day_offset = self._extract_day_offset("".join(request.user_text.split()))
        used_default_day_offset = requested_day_offset is None
        day_offset = requested_day_offset if requested_day_offset is not None else CALENDAR_WRITE_DEFAULT_DAY_OFFSET
        day_start, _, display_tz = self._get_day_time_range(day_offset)
        pending_events = self._build_pending_events(
            todos=todos,
            source_title=source_title,
            day_start=day_start,
        )

        created_events: list[FeishuCalendarEvent] = []
        failed_items: list[str] = []
        for index, pending_event in enumerate(pending_events, start=1):
            try:
                created_event = await self._feishu_service.create_user_calendar_event(
                    user_access_token=user_record.access_token,
                    calendar_id=target_calendar.calendar_id,
                    summary=pending_event.summary,
                    description=pending_event.description,
                    start_time=int(pending_event.start_at.timestamp()),
                    end_time=int(pending_event.end_at.timestamp()),
                    timezone_name=display_tz.tzname(None) or self._settings.calendar_timezone_name,
                    idempotency_key=f"{request.message_id}:{index}",
                )
            except Exception as exc:
                failed_items.append(f"{pending_event.summary}（{exc}）")
                continue
            created_events.append(created_event)

        if not created_events:
            return AgentResult(
                agent_name="calendar",
                success=False,
                reply_text=self._build_write_failure_reply(
                    calendar=target_calendar,
                    failed_items=failed_items,
                    target_date=day_start,
                ),
                error="calendar_write_failed",
                data={
                    "mode": "write",
                    "calendar_id": target_calendar.calendar_id,
                    "calendar_name": target_calendar.summary,
                    "date": day_start.strftime("%Y-%m-%d"),
                    "todos": todos,
                    "failed_items": failed_items,
                },
            )

        reply_text = self._build_write_success_reply(
            calendar=target_calendar,
            created_events=created_events,
            failed_items=failed_items,
            target_date=day_start,
            display_tz=display_tz,
            source_title=source_title,
            used_default_day_offset=used_default_day_offset,
        )
        return AgentResult(
            agent_name="calendar",
            success=True,
            reply_text=reply_text,
            error="calendar_write_partial_failure" if failed_items else None,
            data={
                "mode": "write",
                "calendar_id": target_calendar.calendar_id,
                "calendar_name": target_calendar.summary,
                "owner_name": user_record.name,
                "date": day_start.strftime("%Y-%m-%d"),
                "source_title": source_title,
                "todos": todos,
                "created_events": [
                    self._event_to_payload(event, display_tz)
                    for event in created_events
                ],
                "failed_items": failed_items,
                "used_default_day_offset": used_default_day_offset,
            },
        )

    def _resolve_calendar_intent(
        self,
        *,
        user_text: str,
        current_intent: str | None,
    ) -> CalendarQueryIntent | None:
        """解析日历查询意图。"""

        if not user_text:
            return None

        normalized_text = "".join(user_text.split())
        if not normalized_text:
            return None

        day_offset = self._extract_day_offset(normalized_text)
        has_schedule_keyword = any(keyword in normalized_text for keyword in SCHEDULE_KEYWORDS)
        is_follow_up = current_intent == "calendar" and day_offset is not None

        if has_schedule_keyword:
            if day_offset is not None:
                return CalendarQueryIntent(day_offset=day_offset, needs_clarification=False)
            return CalendarQueryIntent(day_offset=None, needs_clarification=True)

        if is_follow_up:
            return CalendarQueryIntent(day_offset=day_offset, needs_clarification=False)

        return None

    def _extract_day_offset(self, user_text: str) -> int | None:
        """从文本里抽取相对日期。"""

        for date_text, day_offset in DATE_OFFSET_BY_TEXT.items():
            if date_text in user_text:
                return day_offset
        return None

    def _get_day_time_range(
        self,
        day_offset: int,
    ) -> tuple[datetime, datetime, timezone]:
        """按配置时区生成目标日期的查询范围。"""

        display_tz = timezone(
            timedelta(hours=self._settings.calendar_timezone_offset_hours),
            name=self._settings.calendar_timezone_name,
        )
        now = datetime.now(display_tz)
        day_start = datetime.combine(
            now.date() + timedelta(days=day_offset),
            clock_time.min,
            tzinfo=display_tz,
        )
        day_end = day_start + timedelta(days=1)
        return day_start, day_end, display_tz

    def _collect_write_items(
        self,
        *,
        user_text: str,
        document_result: Any,
    ) -> tuple[list[str], str | None]:
        """优先从最近文档结果里拿待办，否则尝试从当前文本里提取事项。"""

        source_title: str | None = None
        if isinstance(document_result, dict):
            source_title = str(document_result.get("title") or "").strip() or None
            raw_todos = document_result.get("selected_todos") or document_result.get("todos") or []
            if isinstance(raw_todos, list):
                todos = [
                    str(item).strip()
                    for item in raw_todos
                    if str(item).strip() and str(item).strip() != "未提及"
                ]
                if todos:
                    return todos, source_title

        normalized_text = "".join(user_text.split())
        if "文档" in normalized_text:
            return [], source_title

        direct_item = self._extract_direct_write_item(user_text)
        if not direct_item:
            return [], source_title
        return [direct_item], source_title

    def _extract_direct_write_item(self, user_text: str) -> str:
        """从当前一句自然语言中抽取单条待办标题。"""

        cleaned = " ".join((user_text or "").split())
        for keyword in CALENDAR_WRITE_KEYWORDS:
            cleaned = cleaned.replace(keyword, " ")
        for filler in WRITE_FILLER_PHRASES:
            cleaned = cleaned.replace(filler, " ")

        cleaned = cleaned.strip()
        cleaned = re.sub(r"^[，。,.；;：:!?！？\s]+", "", cleaned)
        cleaned = re.sub(r"[，。,.；;：:!?！？\s]+$", "", cleaned)
        cleaned = " ".join(cleaned.split())
        if not cleaned or cleaned in GENERIC_WRITE_ITEMS:
            return ""
        return cleaned[:80]

    def _build_pending_events(
        self,
        *,
        todos: list[str],
        source_title: str | None,
        day_start: datetime,
    ) -> list[PendingCalendarEvent]:
        """把待办事项映射成默认的时间段事件。"""

        pending_events: list[PendingCalendarEvent] = []
        first_start = day_start.replace(
            hour=CALENDAR_WRITE_START_HOUR,
            minute=0,
            second=0,
            microsecond=0,
        )
        for index, todo in enumerate(todos):
            start_at = first_start + timedelta(minutes=CALENDAR_WRITE_DURATION_MINUTES * index)
            end_at = start_at + timedelta(minutes=CALENDAR_WRITE_DURATION_MINUTES)
            summary = self._build_event_summary(todo)
            description_lines = []
            if source_title:
                description_lines.append(f"来源文档：《{source_title}》")
            description_lines.extend(
                [
                    "来源：Feishu Agent 自动创建",
                    f"原始待办：{todo}",
                ]
            )
            pending_events.append(
                PendingCalendarEvent(
                    summary=summary,
                    description="\n".join(description_lines),
                    start_at=start_at,
                    end_at=end_at,
                )
            )
        return pending_events

    def _build_event_summary(self, todo: str) -> str:
        """把待办压缩成适合做日历标题的短文本。"""

        summary = re.sub(r"^[\-\*\d\.\)、\(\s]+", "", todo.strip())
        summary = summary or "待办事项"
        summary = summary[:64]
        if not summary.startswith("待办："):
            summary = f"待办：{summary}"
        return summary

    def _build_schedule_reply(
        self,
        *,
        calendar: FeishuCalendar,
        events: list[FeishuCalendarEvent],
        day_start: datetime,
        display_tz: timezone,
        owner_name: str,
    ) -> str:
        """把指定日期的会议列表渲染成群聊可读文本。"""

        header = f"{owner_name} 在 {day_start:%Y-%m-%d} 的会议安排："
        calendar_hint = f"当前读取的日历是《{calendar.summary}》。"

        if not events:
            return "\n".join([header, "当天没有查到会议。", calendar_hint])

        lines = [header]
        for index, event in enumerate(events, start=1):
            line = f"{index}. {self._format_event_time(event, display_tz)} {event.summary}"
            extras: list[str] = []
            if event.location:
                extras.append(f"地点：{event.location}")
            status_text = self._translate_event_status(event.status)
            if status_text:
                extras.append(f"状态：{status_text}")
            if extras:
                line = f"{line} | {'；'.join(extras)}"
            lines.append(line)

        lines.append(calendar_hint)
        return "\n".join(lines)

    def _build_write_source_missing_reply(
        self,
        *,
        user_text: str,
        source_title: str | None,
    ) -> AgentResult:
        """当没有可写入的待办来源时，返回可执行提示。"""

        normalized_text = "".join((user_text or "").split())
        if "文档" in normalized_text:
            title = source_title or "最近文档"
            reply_text = (
                f"我已经看到了与文档相关的写日历请求，但《{title}》里没有明确待办，"
                "或者当前还没有可继承的文档上下文，所以暂时没法创建日历事件。"
            )
        else:
            reply_text = (
                "我没有从这句话里解析出要写入日历的具体事项。"
                "你可以直接说“提醒我明天交周报”，或者先让我总结文档，再说“把刚才文档里的待办加到日历里”。"
            )

        return AgentResult(
            agent_name="calendar",
            success=False,
            reply_text=reply_text,
            error="calendar_write_source_missing",
            data={
                "mode": "write",
                "source_title": source_title,
            },
        )

    def _build_write_failure_reply(
        self,
        *,
        calendar: FeishuCalendar,
        failed_items: list[str],
        target_date: datetime,
    ) -> str:
        """当创建事件全部失败时，返回失败说明。"""

        lines = [
            f"我尝试把待办写入《{calendar.summary}》了，但 {target_date:%Y-%m-%d} 这批事件都没有创建成功。",
        ]
        if failed_items:
            lines.append("失败详情：")
            lines.extend(f"{index}. {item}" for index, item in enumerate(failed_items, start=1))
        return "\n".join(lines)

    def _build_write_success_reply(
        self,
        *,
        calendar: FeishuCalendar,
        created_events: list[FeishuCalendarEvent],
        failed_items: list[str],
        target_date: datetime,
        display_tz: timezone,
        source_title: str | None,
        used_default_day_offset: bool,
    ) -> str:
        """把创建结果渲染成用户可读文本。"""

        if source_title:
            lines = [
                f"已把《{source_title}》里的待办写入《{calendar.summary}》。",
            ]
        else:
            lines = [f"已在《{calendar.summary}》里创建日历事件。"]

        if used_default_day_offset:
            lines.append(
                f"这次没有提供明确日期，我默认安排在 {target_date:%Y-%m-%d} 从 {CALENDAR_WRITE_START_HOUR:02d}:00 起，"
                f"每条 {CALENDAR_WRITE_DURATION_MINUTES} 分钟顺延创建。"
            )
        else:
            lines.append(f"已按 {target_date:%Y-%m-%d} 的时间段创建如下事件：")

        lines.extend(
            f"{index}. {self._format_event_time(event, display_tz)} {event.summary}"
            for index, event in enumerate(created_events, start=1)
        )

        if failed_items:
            lines.append("有部分事项没创建成功：")
            lines.extend(f"{index}. {item}" for index, item in enumerate(failed_items, start=1))

        return "\n".join(lines)

    def _event_to_payload(
        self,
        event: FeishuCalendarEvent,
        display_tz: timezone,
    ) -> dict[str, str]:
        """把事件对象压缩成可序列化结构。"""

        return {
            "summary": event.summary,
            "time_range": self._format_event_time(event, display_tz),
            "location": event.location,
            "status": self._translate_event_status(event.status) or "已确认",
        }

    def _format_event_time(self, event: FeishuCalendarEvent, display_tz: timezone) -> str:
        """格式化单条日程时间。"""

        if event.is_all_day or event.start_time.date:
            if event.start_time.date and event.end_time.date and event.start_time.date != event.end_time.date:
                return f"全天 {event.start_time.date} 至 {event.end_time.date}"
            return "全天"

        start_dt = event.start_time.to_datetime(display_tz)
        end_dt = event.end_time.to_datetime(display_tz)
        if start_dt and end_dt:
            return f"{start_dt:%H:%M}-{end_dt:%H:%M}"
        if start_dt:
            return f"{start_dt:%H:%M} 开始"
        return "时间待定"

    def _translate_event_status(self, status: str) -> str:
        """把飞书事件状态转成中文。"""

        normalized_status = status.strip().lower()
        if normalized_status in {"", "confirmed"}:
            return ""
        if normalized_status == "tentative":
            return "待确认"
        if normalized_status == "cancelled":
            return "已取消"
        return normalized_status

    def _build_calendar_authorization_reply(
        self,
        *,
        sender_open_id: str | None,
        chat_id: str | None,
        purpose: str,
        follow_up_hint: str,
    ) -> str:
        """生成用户授权提示。"""

        try:
            login_url = self._user_token_service.build_login_url(
                sender_open_id=sender_open_id,
                chat_id=chat_id,
            )
        except Exception as exc:
            return f"要{purpose}，需要先完成一次用户授权，但当前授权入口还没有配置好：{exc}"

        return f"要{purpose}，需要先完成一次授权。\n请点击这里授权：{login_url}\n{follow_up_hint}"

    def _build_calendar_write_scope_reply(
        self,
        *,
        sender_open_id: str | None,
        chat_id: str | None,
    ) -> str:
        """当用户已有读权限但缺少写权限时，提示重新授权。"""

        try:
            login_url = self._user_token_service.build_login_url(
                sender_open_id=sender_open_id,
                chat_id=chat_id,
            )
        except Exception as exc:
            return (
                "当前账号已经完成过日历授权，但还缺少“创建日程”权限，"
                f"同时授权入口暂时不可用：{exc}"
            )

        return (
            "当前账号已经授权过读取日历，但还没有把“创建日程”这项权限授予给机器人。\n"
            f"请重新点击这里授权：{login_url}\n"
            "授权成功后，再回到飞书里重新发送“把刚才文档里的待办加到日历里”。"
        )
