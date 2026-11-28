from __future__ import annotations

from typing import Final, Protocol

from vue_rag.application.dto.chat import ChatAnswer, ChatRequest, Citation
from vue_rag.application.dto.retrieval import Evidence, SearchRequest
from vue_rag.application.rag.agent.answer_rendering import (
    citation_label,
    referenced_numbers,
    render_answer,
)
from vue_rag.application.rag.agent.errors import ChatError
from vue_rag.application.rag.agent.prompts import (
    DEFAULT_PROMPT_TEMPLATE,
    INSUFFICIENT_EVIDENCE_TOKEN,
    PromptTemplate,
    build_chat_prompt,
    build_citation_retry_prompt,
)
from vue_rag.ports.models import GenerationProvider, GenerationResult

NOT_ENOUGH_EVIDENCE: Final = (
    "Мне пока не хватает подтверждённой информации, чтобы надёжно ответить. "
    "Попробуйте уточнить вопрос или добавить подходящие материалы."
)
MAX_EVIDENCE_ITEMS: Final = 8


class EvidenceSearch(Protocol):
    def search(self, request: SearchRequest) -> tuple[Evidence, ...]: ...


class ChatService:
    def __init__(
        self,
        search: EvidenceSearch,
        model: GenerationProvider,
        *,
        max_question_chars: int = 2_000,
        max_evidence_items: int = MAX_EVIDENCE_ITEMS,
        max_evidence_chars: int = 12_000,
        max_prompt_chars: int = 16_000,
        prompt_template: PromptTemplate = DEFAULT_PROMPT_TEMPLATE,
    ) -> None:
        if (
            min(
                max_question_chars,
                max_evidence_items,
                max_evidence_chars,
                max_prompt_chars,
            )
            < 1
        ):
            raise ValueError("chat limits must be positive")
        self._search = search
        self._model = model
        self._max_question_chars = max_question_chars
        self._max_evidence_items = max_evidence_items
        self._max_evidence_chars = max_evidence_chars
        self._max_prompt_chars = max_prompt_chars
        self._prompt_template = prompt_template

    def answer(self, request: ChatRequest) -> ChatAnswer:
        if len(request.question) > self._max_question_chars:
            raise ChatError("question exceeds configured character limit")
        evidence = self._search.search(request.search)
        if not evidence:
            return _insufficient_evidence_answer()
        evidence = _evidence_within_budget(
            request.question,
            evidence[: self._max_evidence_items],
            max_evidence_chars=self._max_evidence_chars,
            max_prompt_chars=self._max_prompt_chars,
            template=self._prompt_template,
        )
        if not evidence:
            return _insufficient_evidence_answer()
        if (
            not request.authorization.allow
            or request.authorization.operation != "generation"
        ):
            raise ChatError("explicit generation authorization is required")
        prompt = self._prompt(request.question, evidence)
        generation = self._model.generate(prompt=prompt, model=request.model)
        raw_answer = self._validated_text(generation)
        if raw_answer == INSUFFICIENT_EVIDENCE_TOKEN:
            return _insufficient_evidence_answer()
        try:
            referenced = referenced_numbers(raw_answer, len(evidence))
        except ChatError:
            retry_prompt = self._citation_retry_prompt(prompt, evidence)
            generation = self._model.generate(prompt=retry_prompt, model=request.model)
            raw_answer = self._validated_text(generation)
            if raw_answer == INSUFFICIENT_EVIDENCE_TOKEN:
                return _insufficient_evidence_answer()
            referenced = referenced_numbers(raw_answer, len(evidence))
        answer = render_answer(raw_answer, evidence)
        citations = tuple(
            _citation(number, ordinal, evidence[number - 1])
            for ordinal, number in enumerate(referenced, start=1)
        )
        selected_evidence = tuple(evidence[number - 1] for number in referenced)
        return ChatAnswer(
            answer=answer,
            citations=citations,
            evidence=selected_evidence,
            generated=True,
            provider=generation.provider,
            fallback_used=generation.fallback_used,
            fallback_reason=generation.fallback_reason,
        )

    @staticmethod
    def _validated_text(generation: GenerationResult) -> str:
        if not generation.text.strip():
            raise ChatError("generation provider returned an empty response")
        return generation.text.strip()

    def _prompt(self, question: str, evidence: tuple[Evidence, ...]) -> str:
        return build_chat_prompt(
            question,
            evidence,
            max_evidence_chars=self._max_evidence_chars,
            max_prompt_chars=self._max_prompt_chars,
            template=self._prompt_template,
        )

    def _citation_retry_prompt(
        self, prompt: str, evidence: tuple[Evidence, ...]
    ) -> str:
        return build_citation_retry_prompt(
            prompt,
            len(evidence),
            max_prompt_chars=self._max_prompt_chars,
            template=self._prompt_template,
        )


def _evidence_within_budget(
    question: str,
    evidence: tuple[Evidence, ...],
    *,
    max_evidence_chars: int,
    max_prompt_chars: int,
    template: PromptTemplate,
) -> tuple[Evidence, ...]:
    selected: list[Evidence] = []
    total = 0
    for item in evidence:
        item_chars = len(item.text)
        if total + item_chars > max_evidence_chars:
            break
        candidate = (*selected, item)
        try:
            prompt = build_chat_prompt(
                question,
                candidate,
                max_evidence_chars=max_evidence_chars,
                max_prompt_chars=max_prompt_chars,
                template=template,
            )
            build_citation_retry_prompt(
                prompt,
                len(candidate),
                max_prompt_chars=max_prompt_chars,
                template=template,
            )
        except ChatError:
            break
        selected.append(item)
        total += item_chars
    return tuple(selected)


def _insufficient_evidence_answer() -> ChatAnswer:
    return ChatAnswer(
        answer=NOT_ENOUGH_EVIDENCE,
        citations=(),
        evidence=(),
        generated=False,
    )


def _citation(number: int, ordinal: int, evidence: Evidence) -> Citation:
    return Citation(
        number=number,
        ordinal=ordinal,
        label=citation_label(ordinal, evidence),
        evidence_id=evidence.embedding_id,
        source_kind=evidence.source_kind,
        external_id=evidence.external_id,
        subject_kind=evidence.subject.kind.value,
        subject_id=evidence.subject.id,
        score=evidence.score,
        matched_chunk_position=evidence.matched_chunk_position,
        document_chunk_count=evidence.document_chunk_count,
        context_scope=evidence.context_scope,
        document_id=evidence.document_id,
        document_title=evidence.document_title,
        version_id=evidence.version_id,
        version=evidence.version,
        source_url=evidence.source_url,
        local_path=evidence.local_path,
        excerpt=evidence.text[:3_000],
    )
