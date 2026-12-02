from __future__ import annotations

import re
from urllib.parse import urlsplit

from vue_rag.application.dto.chat import Citation
from vue_rag.application.dto.retrieval import Evidence
from vue_rag.application.rag.agent.errors import ChatError

_CITATION_TOKEN = re.compile(r"\[([^\[\]]*)\]")
_CITATION_CONTENT = re.compile(r"[1-9]\d*(?:\s*,\s*[1-9]\d*)*", re.ASCII)
_SOURCE_PREFIX = {"documentation": "D", "faq": "F", "other": "O"}


def referenced_numbers(answer: str, evidence_count: int) -> tuple[int, ...]:
    ordered: list[int] = []
    for match in _CITATION_TOKEN.finditer(answer):
        numbers = _numbers_in_token(match.group(1))
        for number in numbers:
            if number > evidence_count:
                raise ChatError("generated answer uses an invalid evidence number")
            if number not in ordered:
                ordered.append(number)
    if not ordered:
        raise ChatError("generated answer cites no valid evidence number")
    return tuple(ordered)


def citation_label(ordinal: int, evidence: Evidence) -> str:
    return f"{_SOURCE_PREFIX[evidence.source_kind]}-{ordinal}"


def _escape_url(url: str) -> str:
    return url.replace(" ", "%20").replace("(", "%28").replace(")", "%29")


def _render_link(label: str, evidence: Evidence) -> str:
    source_url = _one_line(evidence.source_url)
    if not _safe_http_url(source_url):
        return f"[{label}]"
    return f"[{label}]({_escape_url(source_url)})"


def _safe_http_url(value: str) -> bool:
    if (
        not value
        or len(value) > 2_048
        or any(character.isspace() for character in value)
    ):
        return False
    parsed = urlsplit(value)
    return bool(
        parsed.scheme in {"http", "https"}
        and parsed.hostname
        and parsed.username is None
        and parsed.password is None
    )


def render_answer(answer: str, evidence: tuple[Evidence, ...]) -> str:
    referenced = referenced_numbers(answer, len(evidence))
    labels = {
        number: citation_label(ordinal, evidence[number - 1])
        for ordinal, number in enumerate(referenced, start=1)
    }

    def replace_token(match: re.Match[str]) -> str:
        numbers = _numbers_in_token(match.group(1))
        if not numbers:
            return match.group(0)
        return "".join(
            _render_link(labels[number], evidence[number - 1]) for number in numbers
        )

    return _CITATION_TOKEN.sub(replace_token, answer)


def render_citation_details(citation: Citation) -> str:
    return _render_reference(
        document_title=citation.document_title,
        source_url=citation.source_url,
        position=citation.matched_chunk_position,
    )


def _numbers_in_token(token: str) -> tuple[int, ...]:
    if _CITATION_CONTENT.fullmatch(token) is None:
        return ()
    ordered: list[int] = []
    for part in token.split(","):
        number = int(part.strip())
        if number not in ordered:
            ordered.append(number)
    return tuple(ordered)


def _render_reference(
    *,
    document_title: str,
    source_url: str,
    position: int | None,
) -> str:
    source = _one_line(source_url) or f"«{_one_line(document_title)}»"
    ordinal = "не указан" if position is None else str(position + 1)
    return f"{source}, чанк {ordinal}"


def _one_line(value: str) -> str:
    return " ".join(value.split())
