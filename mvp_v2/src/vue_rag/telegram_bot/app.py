from __future__ import annotations

import logging
import re
from secrets import token_hex
from uuid import uuid4

import redis
from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from vue_rag.backend.audit import TelegramAudit
from vue_rag.backend.contracts import MessageRequest
from vue_rag.telegram_bot.answer_delivery import split_answer
from vue_rag.telegram_bot.audit import TelegramEventRecorder
from vue_rag.telegram_bot.client import HttpBackendClient, TelegramGatewayError
from vue_rag.telegram_bot.feedback import TelegramFeedbackController
from vue_rag.telegram_bot.keyboards import (
    answer_keyboard,
    profile_keyboard,
    source_url_keyboard,
)
from vue_rag.telegram_bot.source_details import render_source_details, safe_source_url
from vue_rag.telegram_bot.state import (
    ConversationState,
    RedisFeedbackState,
    SourceBundle,
    SourceState,
)

_LOGGER = logging.getLogger("vue_rag.telegram.controller")
_SOURCE_CALLBACK = re.compile(r"source:([0-9a-f]{32}):([1-9]\d{0,2})\Z")


def _has_multiple_questions(text: str) -> bool:
    # Count question endings, not repeated punctuation or URL query separators.
    endings = re.finditer(r"[^\s?!？][ \t]*[?？][?!？]*(?=\s|$)", text)
    return next(endings, None) is not None and next(endings, None) is not None


class ActiveConversationState:
    async def mark_active(self, telegram_user_id: int) -> bool:
        return False

    async def claim_profile_selection(
        self, telegram_user_id: int, profile_id: str
    ) -> bool:
        return True

    async def release_profile_selection(
        self, telegram_user_id: int, profile_id: str
    ) -> None:
        return None


class TelegramController:
    def __init__(
        self,
        *,
        backend: HttpBackendClient,
        state: RedisFeedbackState,
        audit: TelegramAudit,
        allowed_user_ids: frozenset[int],
        conversation_state: ConversationState | None = None,
        source_state: SourceState | None = None,
        debug_sources: bool = False,
        support_contact: str = "@veu_support",
    ) -> None:
        self._backend = backend
        self._events = TelegramEventRecorder(audit)
        self._feedback = TelegramFeedbackController(
            backend=backend,
            state=state,
            events=self._events,
            allowed_user_ids=allowed_user_ids,
        )
        if debug_sources and source_state is None:
            raise ValueError("source state is required when debug sources are enabled")
        self._allowed_user_ids = allowed_user_ids
        self._conversation_state = conversation_state or ActiveConversationState()
        self._source_state = source_state
        self._debug_sources = debug_sources
        self._support_contact = support_contact

    @property
    def feedback(self) -> TelegramFeedbackController:
        return self._feedback

    async def start(self, message: Message) -> None:
        sender = message.from_user
        if sender is None:
            return
        request_id = uuid4().hex
        self._events.transport(
            status="received",
            request_id=request_id,
            user_id=sender.id,
            chat_id=message.chat.id,
            source_message_id=message.message_id,
            action="start_received",
            delivery_status="received",
        )
        if sender.id not in self._allowed_user_ids:
            await message.answer("Доступ запрещён.")
            self._events.transport(
                status="skipped",
                request_id=request_id,
                user_id=sender.id,
                chat_id=message.chat.id,
                source_message_id=message.message_id,
                action="allowlist_rejected",
                delivery_status="skipped",
            )
            return
        try:
            await self._conversation_state.mark_active(sender.id)
            await message.answer(
                "Здравствуйте! Отправьте текстовый вопрос. "
                "Используйте /profiles, чтобы выбрать профиль."
            )
        except (TelegramAPIError, redis.RedisError) as error:
            self._events.error(
                request_id=request_id,
                conversation_id=str(message.chat.id),
                operation="start",
                error_code="service_unavailable",
                exception=error,
            )
            await message.answer("Сервис временно недоступен. Попробуйте позже.")
            return
        self._events.transport(
            status="sent",
            request_id=request_id,
            user_id=sender.id,
            chat_id=message.chat.id,
            source_message_id=message.message_id,
            action="start_sent",
            delivery_status="sent",
        )

    async def question(self, message: Message, *, group_text: str | None = None) -> None:
        sender = message.from_user
        if sender is None:
            return
        group = group_text is not None
        send = message.reply if group else message.answer
        request_id = uuid4().hex
        _LOGGER.debug("message received request_id=%s", request_id)
        self._events.transport(
            status="received",
            request_id=request_id,
            user_id=sender.id,
            chat_id=message.chat.id,
            source_message_id=message.message_id,
            action="message_received",
            delivery_status="received",
        )
        if sender.id not in self._allowed_user_ids:
            await send("Доступ запрещён.")
            self._events.transport(
                status="skipped",
                request_id=request_id,
                user_id=sender.id,
                chat_id=message.chat.id,
                source_message_id=message.message_id,
                action="allowlist_rejected",
                delivery_status="skipped",
            )
            return
        if message.text is None:
            await send("Поддерживаются только текстовые сообщения.")
            self._events.transport(
                status="skipped",
                request_id=request_id,
                user_id=sender.id,
                chat_id=message.chat.id,
                source_message_id=message.message_id,
                action="non_text_rejected",
                delivery_status="skipped",
            )
            return
        if group_text == "":
            await send("Какой у вас вопрос?")
            return
        processing_notice: Message | None = None
        try:
            resumed_after_inactivity = not group and await self._conversation_state.mark_active(
                sender.id
            )
            if resumed_after_inactivity:
                await send(
                    "С возвращением! Я обработаю ваш новый вопрос. "
                    "Профиль можно изменить командой /profiles."
                )
            pending = None if group else await self._feedback.read(sender.id)
            if pending is not None:
                await self._feedback.submit(pending, message.text)
                await self._feedback.delete(sender.id)
                await send("Спасибо за комментарий.")
                self._events.transport(
                    status="sent",
                    request_id=request_id,
                    user_id=sender.id,
                    chat_id=message.chat.id,
                    source_message_id=message.message_id,
                    action="feedback_comment_sent",
                    delivery_status="sent",
                    related_request_id=pending.request_id,
                )
                return
            question = group_text if group_text is not None else message.text
            if _has_multiple_questions(question):
                await send(
                    "Похоже, у вас несколько вопросов. Я отвечаю на один за раз. "
                    "Пришлите отдельно тот, с которого хотите начать."
                )
                self._events.transport(
                    status="sent",
                    request_id=request_id,
                    user_id=sender.id,
                    chat_id=message.chat.id,
                    source_message_id=message.message_id,
                    action="multiple_questions_notice",
                    delivery_status="sent",
                )
                return
            processing_notice = await send(
                "⏳ Обрабатываю запрос. Пожалуйста, подождите."
            )
            self._events.transport(
                status="sent",
                request_id=request_id,
                user_id=sender.id,
                chat_id=message.chat.id,
                source_message_id=message.message_id,
                action="processing_notified",
                delivery_status="sent",
            )
            response = await self._backend.send_message(
                MessageRequest(
                    request_id=request_id,
                    telegram_user_id=sender.id,
                    chat_id=message.chat.id,
                    source_message_id=message.message_id,
                    conversation_id=(f"group:{message.chat.id}:{message.message_thread_id or 0}:{sender.id}"
                                     if group else str(message.chat.id)),
                    message_thread_id=message.message_thread_id if group else None,
                    question=question,
                )
            )
            if response.fallback_used:
                _LOGGER.debug(
                    "fallback notification request_id=%s provider=%s",
                    request_id,
                    response.provider,
                )
                await send(
                    "Основная модель временно недоступна. "
                    "Ответ подготовлен резервной моделью."
                )
                self._events.transport(
                    status="sent",
                    request_id=request_id,
                    user_id=sender.id,
                    chat_id=message.chat.id,
                    source_message_id=message.message_id,
                    action="fallback_notified",
                    delivery_status="sent",
                )
            bundle_token: str | None = None
            if not group and self._debug_sources and response.sources:
                bundle_token = token_hex(16)
                assert self._source_state is not None
                try:
                    await self._source_state.write(
                        SourceBundle(
                            token=bundle_token,
                            request_id=response.request_id,
                            telegram_user_id=sender.id,
                            sources=response.sources,
                        )
                    )
                except (redis.RedisError, ValueError) as error:
                    self._events.error(
                        request_id=request_id,
                        conversation_id=str(message.chat.id),
                        operation="source_state_write",
                        error_code="service_unavailable",
                        exception=error,
                    )
                    bundle_token = None
            answer_text = response.answer
            if not response.sources:
                answer_text = (
                    f"{answer_text}\n\n"
                    "Если вопрос остаётся нерешённым, обратитесь в поддержку: "
                    f"{self._support_contact}"
                )
            source_by_label = {source.label: source for source in response.sources}
            answer_parts = split_answer(answer_text, response.sources)
            for index, part in enumerate(answer_parts):
                part_sources = tuple(
                    source_by_label[label]
                    for label in part.source_labels
                    if label in source_by_label
                )
                await send(
                    part.html,
                    parse_mode="HTML",
                    reply_markup=answer_keyboard(
                        response.request_id,
                        part_sources,
                        bundle_token,
                        include_feedback=not group and index == len(answer_parts) - 1,
                    ),
                )
            self._events.transport(
                status="sent",
                request_id=request_id,
                user_id=sender.id,
                chat_id=message.chat.id,
                source_message_id=message.message_id,
                action="answer_sent",
                delivery_status="sent",
            )
            await self._delete_processing_notice(processing_notice, request_id)
            processing_notice = None
        except (
            TelegramGatewayError,
            TelegramAPIError,
            redis.RedisError,
            ValueError,
        ) as error:
            self._events.error(
                request_id=request_id,
                conversation_id=str(message.chat.id),
                operation="message",
                error_code="service_unavailable",
                exception=error,
            )
            _LOGGER.error(
                "message failed request_id=%s error_type=%s",
                request_id,
                type(error).__name__,
            )
            await self._delete_processing_notice(processing_notice, request_id)
            await send("Сервис временно недоступен. Попробуйте позже.")

    @staticmethod
    async def _delete_processing_notice(
        processing_notice: Message | None, request_id: str
    ) -> None:
        if processing_notice is None:
            return
        try:
            await processing_notice.delete()
        except TelegramAPIError as error:
            _LOGGER.warning(
                "processing notice deletion failed request_id=%s error_type=%s",
                request_id,
                type(error).__name__,
            )

    async def source(self, callback: CallbackQuery, token: str, ordinal: int) -> None:
        request_id, chat_id, source_message_id = self._events.begin_callback(
            callback, action="source_requested"
        )
        sender = callback.from_user
        if sender.id not in self._allowed_user_ids:
            await callback.answer("Доступ запрещён.", show_alert=True)
            self._events.transport(
                status="skipped",
                request_id=request_id,
                user_id=sender.id,
                chat_id=chat_id,
                source_message_id=source_message_id,
                action="allowlist_rejected",
                delivery_status="skipped",
            )
            return
        message = callback.message
        if not isinstance(message, Message) or self._source_state is None:
            await callback.answer("Источник недоступен.", show_alert=True)
            return
        try:
            bundle = await self._source_state.read(sender.id, token)
            if bundle is None:
                await callback.answer(
                    "Сведения об источнике устарели.", show_alert=True
                )
                self._events.transport(
                    status="skipped",
                    request_id=request_id,
                    user_id=sender.id,
                    chat_id=chat_id,
                    source_message_id=source_message_id,
                    action="source_expired",
                    delivery_status="skipped",
                )
                return
            source = next(
                (item for item in bundle.sources if item.ordinal == ordinal), None
            )
            if source is None:
                await callback.answer("Источник недоступен.", show_alert=True)
                return
            url = safe_source_url(source.source_url)
            await message.answer(
                render_source_details(source),
                reply_markup=None if url is None else source_url_keyboard(url),
            )
            await callback.answer()
            self._events.transport(
                status="sent",
                request_id=request_id,
                user_id=sender.id,
                chat_id=chat_id,
                source_message_id=source_message_id,
                action="source_sent",
                delivery_status="sent",
                related_request_id=bundle.request_id,
            )
        except (TelegramAPIError, redis.RedisError, ValueError):
            self._events.error(
                request_id=request_id,
                conversation_id=str(chat_id),
                operation="source_details",
                error_code="service_unavailable",
            )
            await callback.answer("Источник временно недоступен.", show_alert=True)

    async def profiles(self, message: Message) -> None:
        sender = message.from_user
        if sender is None:
            return
        request_id = uuid4().hex
        self._events.transport(
            status="received",
            request_id=request_id,
            user_id=sender.id,
            chat_id=message.chat.id,
            source_message_id=message.message_id,
            action="profiles_requested",
            delivery_status="received",
        )
        if sender.id not in self._allowed_user_ids:
            await message.answer("Доступ запрещён.")
            self._events.transport(
                status="skipped",
                request_id=request_id,
                user_id=sender.id,
                chat_id=message.chat.id,
                source_message_id=message.message_id,
                action="allowlist_rejected",
                delivery_status="skipped",
            )
            return
        try:
            profiles = await self._backend.profiles()
            identifiers = tuple(item.profile_id for item in profiles.profiles)
            await message.answer(
                "Выберите профиль ответа:",
                reply_markup=profile_keyboard(identifiers),
            )
            self._events.transport(
                status="sent",
                request_id=request_id,
                user_id=sender.id,
                chat_id=message.chat.id,
                source_message_id=message.message_id,
                action="profiles_sent",
                delivery_status="sent",
            )
        except (TelegramGatewayError, TelegramAPIError) as error:
            self._events.error(
                request_id=request_id,
                conversation_id=str(message.chat.id),
                operation="profiles",
                error_code="service_unavailable",
                exception=error,
            )
            await message.answer("Выбор профиля временно недоступен.")

    async def select_profile(self, callback: CallbackQuery, profile_id: str) -> None:
        request_id, chat_id, source_message_id = self._events.begin_callback(
            callback, action="profile_selected"
        )
        sender = callback.from_user
        if sender.id not in self._allowed_user_ids:
            await callback.answer("Доступ запрещён.", show_alert=True)
            self._events.transport(
                status="skipped",
                request_id=request_id,
                user_id=sender.id,
                chat_id=chat_id,
                source_message_id=source_message_id,
                action="allowlist_rejected",
                delivery_status="skipped",
            )
            return
        try:
            claimed = await self._conversation_state.claim_profile_selection(
                sender.id, profile_id
            )
        except redis.RedisError as error:
            self._events.error(
                request_id=request_id,
                conversation_id=str(chat_id),
                operation="profile_update",
                error_code="service_unavailable",
                exception=error,
            )
            await callback.answer("Не удалось изменить профиль.", show_alert=True)
            return
        if not claimed:
            await callback.answer("Профиль уже выбран.")
            return
        try:
            await self._backend.select_profile(sender.id, profile_id)
        except (TelegramGatewayError, ValueError) as error:
            await self._conversation_state.release_profile_selection(
                sender.id, profile_id
            )
            self._events.error(
                request_id=request_id,
                conversation_id=str(chat_id),
                operation="profile_update",
                error_code="service_unavailable",
                exception=error,
            )
            await callback.answer("Не удалось изменить профиль.", show_alert=True)
            return
        try:
            message = callback.message
            if isinstance(message, Message):
                await message.edit_text(
                    f"Профиль «{profile_id}» выбран. Теперь отправьте вопрос.",
                    reply_markup=None,
                )
            await callback.answer(f"Профиль: {profile_id}")
            self._events.transport(
                status="sent",
                request_id=request_id,
                user_id=sender.id,
                chat_id=chat_id,
                source_message_id=source_message_id,
                action="profile_updated",
                delivery_status="sent",
            )
        except TelegramAPIError as error:
            self._events.error(
                request_id=request_id,
                conversation_id=str(chat_id),
                operation="profile_confirmation",
                error_code="delivery_failed",
                exception=error,
            )


def build_dispatcher(
    controller: TelegramController, allowed_group_ids: frozenset[int] = frozenset()
) -> Dispatcher:
    dispatcher = Dispatcher()
    router = Router(name="local-rag-gateway")

    router.callback_query.filter(F.message.chat.type == "private")

    @router.message(F.chat.type == "private", Command("start"))
    async def start(message: Message) -> None:
        await controller.start(message)

    @router.message(F.chat.type == "private", Command("profiles"))
    async def profiles(message: Message) -> None:
        await controller.profiles(message)

    @router.callback_query(F.data.startswith("source:"))
    async def source(callback: CallbackQuery) -> None:
        match = _SOURCE_CALLBACK.fullmatch(callback.data or "")
        if match is None:
            await callback.answer("Источник недоступен.", show_alert=True)
            return
        ordinal = int(match.group(2))
        if ordinal > 100:
            await callback.answer("Источник недоступен.", show_alert=True)
            return
        await controller.source(callback, match.group(1), ordinal)

    @router.callback_query(F.data.startswith("profile:"))
    async def profile(callback: CallbackQuery) -> None:
        data = callback.data or ""
        await controller.select_profile(callback, data.removeprefix("profile:"))

    @router.callback_query(F.data.startswith("rate:"))
    async def rate(callback: CallbackQuery) -> None:
        _, request_id, rating = (callback.data or "").split(":", 2)
        await controller.feedback.rate(callback, request_id, int(rating))

    @router.callback_query(F.data.startswith("comment-skip:"))
    async def comment_skip(callback: CallbackQuery) -> None:
        await controller.feedback.submit_without_comment(
            callback, (callback.data or "").removeprefix("comment-skip:")
        )

    @router.callback_query(F.data.startswith("comment-cancel:"))
    async def comment_cancel(callback: CallbackQuery) -> None:
        await controller.feedback.cancel_feedback(
            callback, (callback.data or "").removeprefix("comment-cancel:")
        )

    @router.callback_query(F.data.startswith("skip:"))
    async def skip(callback: CallbackQuery) -> None:
        await controller.feedback.skip_feedback(
            callback, (callback.data or "").removeprefix("skip:")
        )

    @router.message(F.chat.type.in_({"group", "supergroup"}), F.chat.id.in_(allowed_group_ids), F.text)
    async def group_question(message: Message, bot: Bot) -> None:
        text = message.text or ""
        mention = next((entity for entity in message.entities or ()
                        if entity.type == "mention" and entity.offset == 0), None)
        if mention is None:
            return
        username = (await bot.me()).username
        if not username or mention.extract_from(text).casefold() != f"@{username}".casefold():
            return
        await controller.question(message, group_text=text[mention.length:].strip())

    @router.message(F.chat.type == "private")
    async def question(message: Message) -> None:
        await controller.question(message)

    dispatcher.include_router(router)
    return dispatcher
