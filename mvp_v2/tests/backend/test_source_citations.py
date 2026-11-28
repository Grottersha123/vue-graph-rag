from __future__ import annotations

import pytest

from vue_rag.application.dto.chat import ChatRequest
from vue_rag.application.dto.retrieval import (
    EmbeddingPurpose,
    EmbeddingSpaceIdentity,
    Evidence,
    SearchRequest,
    SubjectKind,
)
from vue_rag.application.ingestion_contracts import ModelAuthorization
from vue_rag.application.rag.agent.answer_rendering import render_answer
from vue_rag.application.rag.agent.chat import ChatService
from vue_rag.application.rag.agent.errors import ChatError
from vue_rag.backend.service import GatewayChatService
from vue_rag.ports.models import GenerationResult


class _Search:
    def __init__(self, evidence: tuple[Evidence, ...]) -> None:
        self._evidence = evidence

    def search(self, request: SearchRequest) -> tuple[Evidence, ...]:
        return self._evidence


class _Model:
    def __init__(self, answer: str) -> None:
        self._answer = answer

    def generate(self, *, prompt: str, model: str) -> GenerationResult:
        return GenerationResult(text=self._answer, provider="test")


def _evidence(index: int, source_kind: str, text: str = "fact") -> Evidence:
    return Evidence.model_validate(
        {
            "subject": {"kind": SubjectKind.CHUNK, "id": f"chunk-{index}"},
            "embedding_id": f"embedding-{index}",
            "score": 0.9,
            "text": text,
            "matched_chunk_position": index,
            "document_chunk_count": 3,
            "context_scope": "chunk_window",
            "document_id": f"document-{index}",
            "document_title": f"Document {index}",
            "external_id": f"{source_kind}:{index}",
            "knowledge_kind": "support",
            "source_kind": source_kind,
            "source_url": "",
            "version_id": f"version-{index}",
            "version": 1,
            "local_path": f"documents/{index}.md",
            "source_type": "local_file",
            "statuses": (),
            "roles": (),
            "processes": (),
            "linked_document_ids": (),
        }
    )


def _request() -> ChatRequest:
    search = SearchRequest(
        question="Question?",
        space=EmbeddingSpaceIdentity(
            provider="test", model="embed", model_version="v1", dimension=2
        ),
        purposes=(EmbeddingPurpose.CHUNK_RETRIEVAL,),
        limit=8,
        authorization=ModelAuthorization(allow=True, operation="embedding"),
    )
    return ChatRequest(
        question="Question?",
        search=search,
        model="chat",
        model_version="v1",
        authorization=ModelAuthorization(allow=True, operation="generation"),
    )


def test_render_answer_assigns_global_typed_labels_and_reuses_them() -> None:
    evidence = (
        _evidence(1, "faq"),
        _evidence(2, "documentation"),
        _evidence(3, "other"),
    )

    rendered = render_answer("Docs [2], FAQ [1], docs [2], other [3].", evidence)

    assert rendered == "Docs [D-1], FAQ [F-2], docs [D-1], other [O-3]."


def test_render_answer_rejects_unknown_evidence_number() -> None:
    with pytest.raises(ChatError, match="invalid evidence number"):
        render_answer("Unknown [2]", (_evidence(1, "faq"),))


def test_chat_service_returns_only_cited_sources_with_bounded_excerpt() -> None:
    evidence = (
        _evidence(1, "faq"),
        _evidence(2, "documentation", "x" * 3_100),
        _evidence(3, "other"),
    )
    chat = ChatService(_Search(evidence), _Model("Use [2], then [1], again [2]."))

    answer = chat.answer(_request())

    assert answer.answer == "Use [D-1], then [F-2], again [D-1]."
    assert [item.label for item in answer.citations] == ["D-1", "F-2"]
    assert [item.evidence_id for item in answer.citations] == [
        "embedding-2",
        "embedding-1",
    ]
    assert len(answer.citations[0].excerpt) == 3_000
    assert len(answer.evidence) == 2

    summaries = tuple(GatewayChatService._source(item) for item in answer.citations)
    assert [item.label for item in summaries] == ["D-1", "F-2"]
    assert summaries[0].subject_id == "chunk-2"
