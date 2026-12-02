from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
import redis
from aiogram.types import CallbackQuery, Chat, Message, User

from vue_rag.backend.audit import TelegramAudit
from vue_rag.backend.config import ConfigurationError
from vue_rag.backend.contracts import MessageResponse, SourceSummary
from vue_rag.telegram_bot.app import TelegramController
from vue_rag.telegram_bot.client import HttpBackendClient
from vue_rag.telegram_bot.config import TelegramSettings
from vue_rag.telegram_bot.keyboards import answer_keyboard
from vue_rag.telegram_bot.source_details import (
    MAX_SOURCE_DETAIL_CHARS,
    render_source_details,
    safe_source_url,
)
from vue_rag.telegram_bot.state import (
    ConversationState,
    RedisFeedbackState,
    RedisSourceState,
    SourceBundle,
    SourceState,
)


class MemoryRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.values.get(key)

    async def setex(self, key: str, ttl_seconds: int, value: str) -> bool:
        self.values[key] = value
        self.ttls[key] = ttl_seconds
        return True

    async def delete(self, key: str) -> int:
        return int(self.values.pop(key, None) is not None)


def source_summary(**updates: object) -> SourceSummary:
    values: dict[str, object] = {
        "ordinal": 1,
        "label": "D-1",
        "evidence_id": "embedding-1",
        "source_kind": "documentation",
        "external_id": "doc:one",
        "subject_kind": "chunk",
        "subject_id": "chunk-1",
        "document_id": "document-1",
        "title": "Document One",
        "matched_chunk_position": 0,
        "context_scope": "chunk_window",
        "source_url": "https://example.test/document",
        "local_path": "documents/one.md",
        "score": 0.9,
        "excerpt": "bounded evidence",
    }
    values.update(updates)
    return SourceSummary.model_validate(values)


def settings_values() -> dict[str, str]:
    return {
        "TELEGRAM_BOT_TOKEN": "123456:abcdefghijklmnopqrstuvwxyzABCDEFGH",
        "MVP_V2_BACKEND_TOKEN": "x" * 32,
        "TELEGRAM_ALLOWED_USER_IDS": "42",
    }


def test_debug_source_settings_are_strict_and_bounded() -> None:
    values = settings_values()
    settings = TelegramSettings.from_environment(values)
    assert settings.debug_sources is False
    assert settings.source_ttl_seconds == 900

    values["MVP_V2_TELEGRAM_DEBUG_SOURCES"] = "true"
    values["MVP_V2_TELEGRAM_SOURCE_TTL_SECONDS"] = "120"
    settings = TelegramSettings.from_environment(values)
    assert settings.debug_sources is True
    assert settings.source_ttl_seconds == 120

    values["MVP_V2_TELEGRAM_DEBUG_SOURCES"] = "yes"
    with pytest.raises(ConfigurationError, match="must be true or false"):
        TelegramSettings.from_environment(values)
    values["MVP_V2_TELEGRAM_DEBUG_SOURCES"] = "false"
    values["MVP_V2_TELEGRAM_SOURCE_TTL_SECONDS"] = "86401"
    with pytest.raises(ConfigurationError, match="cannot exceed"):
        TelegramSettings.from_environment(values)


def test_source_bundle_round_trip_ttl_and_user_isolation() -> None:
    async def scenario() -> None:
        redis = MemoryRedis()
        state = RedisSourceState(redis, ttl_seconds=120)
        bundle = SourceBundle(
            token="a" * 32,
            request_id="request-1",
            telegram_user_id=42,
            sources=(source_summary(),),
        )

        await state.write(bundle)

        key = f"mvp-v2:source-bundle:42:{'a' * 32}"
        assert redis.ttls == {key: 120}
        assert await state.read(42, "a" * 32) == bundle
        assert await state.read(7, "a" * 32) is None
        assert "bounded evidence" not in f"source:{'a' * 32}:1"

    asyncio.run(scenario())


def test_answer_keyboard_combines_sources_and_feedback_with_bounded_callbacks() -> None:
    sources = (
        source_summary(),
        source_summary(
            ordinal=2,
            label="F-2",
            source_kind="faq",
            external_id="faq:two",
        ),
    )

    keyboard = answer_keyboard("request-1", sources, "b" * 32)

    assert [button.text for button in keyboard.inline_keyboard[0]] == ["D-1", "F-2"]
    callbacks = [button.callback_data for button in keyboard.inline_keyboard[0]]
    assert all(value is not None and len(value.encode()) <= 64 for value in callbacks)
    assert [button.text for button in keyboard.inline_keyboard[-1]] == [
        "1",
        "2",
        "3",
        "4",
        "5",
        "Пропустить",
    ]

    normal = answer_keyboard("request-1", sources, None)
    assert len(normal.inline_keyboard) == 1
    assert normal.inline_keyboard[0][0].callback_data == "rate:request-1:1"


def test_source_details_are_bounded_and_reject_unsafe_urls() -> None:
    source = source_summary(title="Title\nwith tab\tspacing", excerpt="x" * 3_000)

    rendered = render_source_details(source)

    assert len(rendered) <= MAX_SOURCE_DETAIL_CHARS
    assert "Документ: Title with tab spacing" in rendered
    assert safe_source_url(source.source_url) == source.source_url
    assert safe_source_url("https://user:secret@example.test/path") is None
    assert safe_source_url("file:///tmp/document") is None
    assert safe_source_url("javascript:alert(1)") is None


class UnusedFeedbackState:
    async def read(self, telegram_user_id: int) -> None:
        return None


class MemorySourceState:
    def __init__(self, bundle: SourceBundle | None = None) -> None:
        self.bundle = bundle
        self.reads: list[tuple[int, str]] = []
        self.writes: list[SourceBundle] = []
        self.error: Exception | None = None

    async def read(self, telegram_user_id: int, token: str) -> SourceBundle | None:
        self.reads.append((telegram_user_id, token))
        if self.error is not None:
            raise self.error
        return self.bundle

    async def write(self, value: SourceBundle) -> None:
        self.writes.append(value)


class ActiveConversation:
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


class MessageBackend:
    def __init__(
        self, response: MessageResponse, events: list[str] | None = None
    ) -> None:
        self.response = response
        self.events = events

    async def send_message(self, request: object) -> MessageResponse:
        if self.events is not None:
            self.events.append("backend")
        return self.response


def _controller(
    tmp_path: Path,
    source_state: MemorySourceState,
    *,
    allowed_user_ids: frozenset[int] = frozenset({42}),
    backend: object | None = None,
    debug_sources: bool = True,
) -> TelegramController:
    audit = TelegramAudit(tmp_path)
    audit.prepare()
    return TelegramController(
        backend=cast(HttpBackendClient, backend or object()),
        state=cast(RedisFeedbackState, UnusedFeedbackState()),
        audit=audit,
        allowed_user_ids=allowed_user_ids,
        conversation_state=cast(ConversationState, ActiveConversation()),
        source_state=cast(SourceState, source_state),
        debug_sources=debug_sources,
    )


def _callback(user_id: int) -> tuple[CallbackQuery, list[tuple[str, bool]], list[str]]:
    user = User(id=user_id, is_bot=False, first_name="Tester")
    message = Message(
        message_id=7,
        date=datetime.now(UTC),
        chat=Chat(id=-100, type="private"),
        from_user=user,
        text="answer",
    )
    message_answers: list[str] = []

    async def answer_message(text: str, **kwargs: object) -> None:
        message_answers.append(text)

    object.__setattr__(message, "answer", answer_message)
    callback = CallbackQuery(
        id="callback-1",
        from_user=user,
        chat_instance="chat-instance",
        message=message,
        data=f"source:{'a' * 32}:1",
    )
    callback_answers: list[tuple[str, bool]] = []

    async def answer_callback(
        text: str = "", *, show_alert: bool = False, **kwargs: object
    ) -> None:
        callback_answers.append((text, show_alert))

    object.__setattr__(callback, "answer", answer_callback)
    return callback, callback_answers, message_answers


def test_source_controller_allows_owner_and_denies_other_user(tmp_path: Path) -> None:
    async def scenario() -> None:
        bundle = SourceBundle(
            token="a" * 32,
            request_id="request-1",
            telegram_user_id=42,
            sources=(source_summary(),),
        )
        state = MemorySourceState(bundle)
        callback, callback_answers, message_answers = _callback(42)

        await _controller(tmp_path, state).source(callback, "a" * 32, 1)

        assert state.reads == [(42, "a" * 32)]
        assert callback_answers == [("", False)]
        assert "Источник: D-1" in message_answers[0]

        denied_state = MemorySourceState(bundle)
        denied, denied_answers, denied_messages = _callback(7)
        await _controller(
            tmp_path / "denied", denied_state
        ).source(denied, "a" * 32, 1)
        assert denied_state.reads == []
        assert denied_answers == [("Доступ запрещён.", True)]
        assert denied_messages == []

    asyncio.run(scenario())


def test_source_controller_handles_expiration_and_redis_error(tmp_path: Path) -> None:
    async def scenario() -> None:
        expired_state = MemorySourceState()
        expired, expired_answers, _ = _callback(42)
        await _controller(tmp_path, expired_state).source(expired, "a" * 32, 1)
        assert expired_answers == [("Сведения об источнике устарели.", True)]

        failed_state = MemorySourceState()
        failed_state.error = redis.RedisError("unavailable")
        failed, failed_answers, _ = _callback(42)
        await _controller(tmp_path / "failed", failed_state).source(
            failed, "a" * 32, 1
        )
        assert failed_answers == [("Источник временно недоступен.", True)]

    asyncio.run(scenario())


def test_question_persists_sources_only_in_debug_mode(tmp_path: Path) -> None:
    async def scenario() -> None:
        response = MessageResponse(
            request_id="request-1",
            answer="Answer [D-1]",
            sources=(source_summary(),),
            profile_id="support-v1",
            prompt_version="support-v1",
            duration_ms=1,
            provider="test",
        )
        backend = MessageBackend(response)
        debug_state = MemorySourceState()
        user = User(id=42, is_bot=False, first_name="Tester")
        message = Message(
            message_id=7,
            date=datetime.now(UTC),
            chat=Chat(id=-100, type="private"),
            from_user=user,
            text="Question",
        )
        keyboards: list[object] = []

        async def answer_message(text: str, **kwargs: object) -> None:
            keyboards.append(kwargs.get("reply_markup"))

        object.__setattr__(message, "answer", answer_message)
        await _controller(
            tmp_path,
            debug_state,
            backend=backend,
            debug_sources=True,
        ).question(message)
        assert len(debug_state.writes) == 1
        debug_keyboard = keyboards[-1]
        assert debug_keyboard.inline_keyboard[0][0].text == "D-1"

        normal_state = MemorySourceState()
        keyboards.clear()
        await _controller(
            tmp_path / "normal",
            normal_state,
            backend=backend,
            debug_sources=False,
        ).question(message)
        assert normal_state.writes == []
        normal_keyboard = keyboards[-1]
        assert normal_keyboard.inline_keyboard[0][0].text == "1"

    asyncio.run(scenario())


def test_debug_source_end_to_end_smoke_keeps_feedback_controls(tmp_path: Path) -> None:
    async def scenario() -> None:
        sources = (
            source_summary(),
            source_summary(
                ordinal=2,
                label="F-2",
                source_kind="faq",
                external_id="faq:two",
                subject_id="chunk-2",
                document_id="document-2",
                title="FAQ Two",
                source_url="",
            ),
        )
        response = MessageResponse(
            request_id="request-mixed",
            answer="Documentation [D-1], FAQ [F-2]",
            sources=sources,
            profile_id="support-v1",
            prompt_version="support-v1",
            duration_ms=1,
            provider="test",
        )
        state = MemorySourceState()
        events: list[str] = []
        controller = _controller(
            tmp_path,
            state,
            backend=MessageBackend(response, events),
            debug_sources=True,
        )
        user = User(id=42, is_bot=False, first_name="Tester")
        question = Message(
            message_id=7,
            date=datetime.now(UTC),
            chat=Chat(id=-100, type="private"),
            from_user=user,
            text="Question",
        )
        keyboards: list[object] = []

        async def answer_question(text: str, **kwargs: object) -> None:
            events.append(f"message:{text}")
            keyboards.append(kwargs.get("reply_markup"))

        object.__setattr__(question, "answer", answer_question)
        await controller.question(question)

        assert events[:3] == [
            "message:⏳ Обрабатываю запрос. Пожалуйста, подождите.",
            "backend",
            "message:Documentation [D-1], FAQ [F-2]",
        ]
        bundle = state.writes[0]
        state.bundle = bundle
        keyboard = keyboards[-1]
        assert [button.text for button in keyboard.inline_keyboard[0]] == [
            "D-1",
            "F-2",
        ]
        assert keyboard.inline_keyboard[-1][0].callback_data.startswith("rate:")

        first, _, first_messages = _callback(42)
        second, _, second_messages = _callback(42)
        await controller.source(first, bundle.token, 1)
        await controller.source(second, bundle.token, 2)

        assert "Источник: D-1" in first_messages[0]
        assert "Источник: F-2" in second_messages[0]

    asyncio.run(scenario())
