from __future__ import annotations

from urllib.parse import urlsplit

from vue_rag.backend.contracts import SourceSummary

MAX_SOURCE_DETAIL_CHARS = 3_800


def safe_source_url(value: str) -> str | None:
    if (
        not value
        or len(value) > 2_048
        or any(character.isspace() for character in value)
    ):
        return None
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    return value


def render_source_details(source: SourceSummary) -> str:
    position = (
        "не указана"
        if source.matched_chunk_position is None
        else str(source.matched_chunk_position)
    )
    external_id = source.external_id or "не указан"
    lines = [
        f"Источник: {source.label}",
        f"Тип: {source.source_kind}",
        f"Документ: {_one_line(source.title)}",
        f"Document ID: {source.document_id}",
        f"External ID: {external_id}",
        f"Subject: {source.subject_kind}:{source.subject_id}",
        f"Позиция chunk: {position}",
        f"Scope: {source.context_scope}",
        f"Score: {source.score:.6f}",
        "",
        "Evidence:",
        source.excerpt,
    ]
    text = "\n".join(lines)
    if len(text) <= MAX_SOURCE_DETAIL_CHARS:
        return text
    return f"{text[: MAX_SOURCE_DETAIL_CHARS - 1]}…"


def _one_line(value: str) -> str:
    return " ".join(value.split())
