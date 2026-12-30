from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from vue_rag.application.dto.retrieval import ContextScope
from vue_rag.domain.base import ContractModel
from vue_rag.ports.models import FallbackReason

TelegramUserId = Annotated[int, Field(strict=True, ge=1)]
TelegramChatId = Annotated[int, Field(strict=True)]
TelegramMessageId = Annotated[int, Field(strict=True, ge=1)]
RequestId = Annotated[
    str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._-]+$")
]
ConversationId = Annotated[str, Field(min_length=1, max_length=128)]
Question = Annotated[str, Field(min_length=1, max_length=2_000)]
ProfileId = Annotated[
    str, Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
]


class MessageRequest(ContractModel):
    request_id: RequestId
    telegram_user_id: TelegramUserId
    chat_id: TelegramChatId
    source_message_id: TelegramMessageId
    conversation_id: ConversationId
    message_thread_id: TelegramMessageId | None = None
    question: Question
    profile_id: ProfileId | None = None

    @model_validator(mode="after")
    def conversation_matches_chat(self) -> MessageRequest:
        expected = str(self.chat_id)
        if self.chat_id < 0 and self.conversation_id.startswith("group:"):
            expected = f"group:{self.chat_id}:{self.message_thread_id or 0}:{self.telegram_user_id}"
        if self.conversation_id != expected:
            raise ValueError("conversation_id must equal chat_id or the scoped group ID")
        return self


class SourceSummary(ContractModel):
    ordinal: Annotated[int, Field(strict=True, ge=1, le=100)]
    label: Annotated[str, Field(pattern=r"^[DFO]-[1-9]\d{0,2}$")]
    evidence_id: str
    source_kind: Literal["documentation", "faq", "other"]
    external_id: str
    subject_kind: Literal["chunk", "asset"]
    subject_id: str
    document_id: str
    title: str
    matched_chunk_position: Annotated[int, Field(strict=True, ge=0)] | None
    context_scope: ContextScope
    source_url: str
    local_path: str
    score: Annotated[float, Field(strict=True, allow_inf_nan=False)]
    excerpt: Annotated[str, Field(min_length=1, max_length=3_000)]

    @model_validator(mode="after")
    def label_matches_metadata(self) -> SourceSummary:
        prefixes = {"documentation": "D", "faq": "F", "other": "O"}
        if self.label != f"{prefixes[self.source_kind]}-{self.ordinal}":
            raise ValueError("source label must match source kind and ordinal")
        return self


class MessageResponse(ContractModel):
    request_id: RequestId
    answer: str
    sources: tuple[SourceSummary, ...]
    profile_id: ProfileId
    prompt_version: str
    duration_ms: Annotated[int, Field(strict=True, ge=0)]
    provider: str | None = None
    fallback_used: bool = False
    fallback_reason: FallbackReason | None = None


class ProfileSummary(ContractModel):
    profile_id: ProfileId
    display_name: str
    is_default: bool


class ProfilesResponse(ContractModel):
    profiles: tuple[ProfileSummary, ...]
    default_profile_id: ProfileId


class ProfileSelectionRequest(ContractModel):
    profile_id: ProfileId


class ProfileSelectionResponse(ContractModel):
    telegram_user_id: TelegramUserId
    profile_id: ProfileId


class FeedbackRequest(ContractModel):
    request_id: RequestId
    telegram_user_id: TelegramUserId
    conversation_id: ConversationId
    rating: Annotated[int, Field(strict=True, ge=1, le=5)]
    comment: Annotated[str, Field(max_length=2_000)] | None = None


class FeedbackResponse(ContractModel):
    accepted: Literal[True]
    request_id: RequestId


class HealthHttpResponse(ContractModel):
    status: Literal["ready", "not_ready"]
    database: bool
    ollama: bool
    redis: bool
    audit: bool


class ErrorHttpResponse(ContractModel):
    error: Literal[
        "invalid_request",
        "unauthorized",
        "forbidden",
        "not_found",
        "overloaded",
        "service_unavailable",
        "internal_error",
    ]
    detail: str
