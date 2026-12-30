from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, Literal
from uuid import uuid4

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, TelegramObject, Update

from vue_rag.backend.audit import (
    ErrorEvent,
    TelegramAudit,
    TelegramEvent,
    TelegramIncomingEvent,
    event_envelope,
    exception_diagnostics,
)


class IncomingUpdateAudit(BaseMiddleware):
    def __init__(self, audit: TelegramAudit, allowed_groups: frozenset[int]) -> None:
        self._writer = audit.telegram_writer
        self._allowed_groups = allowed_groups

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        if isinstance(event, Update):
            chat = data.get("event_chat")
            chat_id = chat.id if chat else None
            denied = (event.message is not None and chat is not None
                      and chat.type in {"group", "supergroup"} and chat_id not in self._allowed_groups)
            self._writer.append(TelegramIncomingEvent.model_validate({
                **event_envelope(component="telegram", event_type="incoming", request_id=None,
                                 conversation_id=str(chat_id) if chat else None, status="received"),
                "update_id": event.update_id, "update_type": event.event_type,
                "chat_id": chat_id, "action": "group_not_allowed" if denied else "update_received",
            }))
        return await handler(event, data)


class TelegramEventRecorder:
    def __init__(self, audit: TelegramAudit) -> None:
        self._audit = audit

    def transport(
        self,
        *,
        status: Literal["received", "sent", "failed", "skipped"],
        request_id: str,
        user_id: int,
        chat_id: int,
        source_message_id: int | None,
        action: str,
        delivery_status: str,
        related_request_id: str | None = None,
    ) -> None:
        self._audit.telegram_writer.append(
            TelegramEvent.model_validate(
                {
                    **event_envelope(
                        component="telegram",
                        event_type="transport",
                        request_id=request_id,
                        conversation_id=str(chat_id),
                        status=status,
                    ),
                    "user_id": user_id,
                    "chat_id": chat_id,
                    "source_message_id": source_message_id,
                    "action": action,
                    "delivery_status": delivery_status,
                    "related_request_id": related_request_id,
                }
            )
        )

    def error(
        self,
        *,
        request_id: str,
        conversation_id: str,
        operation: str,
        error_code: str,
        exception: BaseException | None = None,
    ) -> None:
        error, formatted_traceback = exception_diagnostics(exception)
        self._audit.error_writer.append(
            ErrorEvent.model_validate(
                {
                    **event_envelope(
                        component="telegram",
                        event_type="error",
                        request_id=request_id,
                        conversation_id=conversation_id,
                        status="error",
                    ),
                    "operation": operation,
                    "error_code": error_code,
                    "message": "The Telegram operation could not be completed.",
                    "error": error,
                    "traceback": formatted_traceback,
                }
            )
        )

    @staticmethod
    def callback_coordinates(callback: CallbackQuery) -> tuple[int, int | None]:
        message = callback.message
        if message is None:
            return callback.from_user.id, None
        return message.chat.id, message.message_id

    def begin_callback(
        self,
        callback: CallbackQuery,
        *,
        action: str,
        related_request_id: str | None = None,
    ) -> tuple[str, int, int | None]:
        request_id = uuid4().hex
        chat_id, source_message_id = self.callback_coordinates(callback)
        self.transport(
            status="received",
            request_id=request_id,
            user_id=callback.from_user.id,
            chat_id=chat_id,
            source_message_id=source_message_id,
            action=action,
            delivery_status="received",
            related_request_id=related_request_id,
        )
        return request_id, chat_id, source_message_id
