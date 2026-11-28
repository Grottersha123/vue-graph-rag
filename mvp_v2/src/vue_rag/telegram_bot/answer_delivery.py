from __future__ import annotations

import html
import re
from dataclasses import dataclass

from vue_rag.backend.contracts import SourceSummary
from vue_rag.telegram_bot.source_details import safe_source_url

MAX_TELEGRAM_ANSWER_CHARS = 3_900
_CITATION = re.compile(r"\[(?P<label>[DFO]-[1-9]\d{0,2})\](?:\((?P<url>[^)\s]+)\))?")
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])(?:[ \t]+|\n+)")


@dataclass(frozen=True, slots=True)
class AnswerPart:
    html: str
    source_labels: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Segment:
    text: str
    source_labels: tuple[str, ...]


def split_answer(
    answer: str,
    sources: tuple[SourceSummary, ...],
    *,
    max_chars: int = MAX_TELEGRAM_ANSWER_CHARS,
) -> tuple[AnswerPart, ...]:
    if not 100 <= max_chars <= 4_096:
        raise ValueError("Telegram answer limit must be between 100 and 4096")
    source_by_label = {source.label: source for source in sources}
    segments = _segments(answer.strip(), source_by_label, max_chars)
    grouped = _group_by_evidence(segments, source_by_label, max_chars)
    return tuple(
        AnswerPart(
            html=_render_html(text, source_by_label),
            source_labels=labels,
        )
        for text, labels in grouped
    )


def _segments(
    answer: str,
    sources: dict[str, SourceSummary],
    max_chars: int,
) -> tuple[_Segment, ...]:
    paragraphs = tuple(part for part in re.split(r"\n{2,}", answer) if part)
    result: list[_Segment] = []
    for paragraph in paragraphs or (answer,):
        for piece in _split_oversized(paragraph, sources, max_chars):
            result.append(
                _Segment(
                    text=piece,
                    source_labels=_source_labels(piece, frozenset(sources)),
                )
            )
    return tuple(result)


def _split_oversized(
    text: str,
    sources: dict[str, SourceSummary],
    max_chars: int,
) -> tuple[str, ...]:
    if _visible_length(text, sources) <= max_chars:
        return (text,)
    sentences = tuple(part for part in _SENTENCE_BOUNDARY.split(text) if part)
    pieces: list[str] = []
    current = ""
    for sentence in sentences:
        if _visible_length(sentence, sources) > max_chars:
            if current:
                pieces.append(current)
                current = ""
            pieces.extend(_split_words(sentence, sources, max_chars))
            continue
        candidate = sentence if not current else f"{current} {sentence}"
        if _visible_length(candidate, sources) <= max_chars:
            current = candidate
        else:
            pieces.append(current)
            current = sentence
    if current:
        pieces.append(current)
    return tuple(pieces)


def _split_words(
    text: str,
    sources: dict[str, SourceSummary],
    max_chars: int,
) -> tuple[str, ...]:
    pieces: list[str] = []
    current = ""
    for word in text.split():
        candidate = word if not current else f"{current} {word}"
        if _visible_length(candidate, sources) <= max_chars:
            current = candidate
            continue
        if current:
            pieces.append(current)
        if _visible_length(word, sources) <= max_chars:
            current = word
            continue
        pieces.extend(_split_token_aware(word, sources, max_chars))
        current = ""
    if current:
        pieces.append(current)
    return tuple(pieces)


def _group_by_evidence(
    segments: tuple[_Segment, ...],
    sources: dict[str, SourceSummary],
    max_chars: int,
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    grouped: list[tuple[str, tuple[str, ...]]] = []
    text = ""
    labels: list[str] = []

    def flush() -> None:
        nonlocal text, labels
        if text:
            grouped.append((text, tuple(labels)))
        text = ""
        labels = []

    for segment in segments:
        labels_changed = bool(
            text
            and labels
            and segment.source_labels
            and set(labels) != set(segment.source_labels)
        )
        candidate = segment.text if not text else f"{text}\n\n{segment.text}"
        if labels_changed or (text and _visible_length(candidate, sources) > max_chars):
            flush()
            candidate = segment.text
        text = candidate
        for label in segment.source_labels:
            if label not in labels:
                labels.append(label)
    flush()
    return tuple(grouped)


def _source_labels(text: str, known_labels: frozenset[str]) -> tuple[str, ...]:
    labels: list[str] = []
    for match in _CITATION.finditer(text):
        label = match.group("label")
        if label in known_labels and label not in labels:
            labels.append(label)
    return tuple(labels)


def _visible_text(text: str, sources: dict[str, SourceSummary]) -> str:
    def replace(match: re.Match[str]) -> str:
        label = match.group("label")
        source = sources.get(label)
        url = None if source is None else safe_source_url(source.source_url)
        return label if match.group("url") and url is not None else f"[{label}]"

    return _CITATION.sub(replace, text)


def _visible_length(text: str, sources: dict[str, SourceSummary]) -> int:
    return len(_visible_text(text, sources).encode("utf-16-le")) // 2


def _split_token_aware(
    text: str,
    sources: dict[str, SourceSummary],
    max_chars: int,
) -> tuple[str, ...]:
    units: list[str] = []
    cursor = 0
    for match in _CITATION.finditer(text):
        units.extend(_split_utf16(text[cursor : match.start()], max_chars))
        units.append(match.group(0))
        cursor = match.end()
    units.extend(_split_utf16(text[cursor:], max_chars))

    pieces: list[str] = []
    current = ""
    for unit in units:
        candidate = f"{current}{unit}"
        if current and _visible_length(candidate, sources) > max_chars:
            pieces.append(current)
            current = unit
        else:
            current = candidate
    if current:
        pieces.append(current)
    return tuple(pieces)


def _split_utf16(text: str, max_units: int) -> tuple[str, ...]:
    pieces: list[str] = []
    start = 0
    units = 0
    for index, character in enumerate(text):
        character_units = 2 if ord(character) > 0xFFFF else 1
        if units + character_units > max_units:
            pieces.append(text[start:index])
            start = index
            units = 0
        units += character_units
    if start < len(text):
        pieces.append(text[start:])
    return tuple(piece for piece in pieces if piece)


def _render_html(text: str, sources: dict[str, SourceSummary]) -> str:
    parts: list[str] = []
    cursor = 0
    for match in _CITATION.finditer(text):
        parts.append(html.escape(text[cursor : match.start()]))
        label = match.group("label")
        source = sources.get(label)
        url = None if source is None else safe_source_url(source.source_url)
        if match.group("url") and url is not None:
            parts.append(
                f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>'
            )
        else:
            parts.append(html.escape(f"[{label}]"))
        cursor = match.end()
    parts.append(html.escape(text[cursor:]))
    return "".join(parts)
