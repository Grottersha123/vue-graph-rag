from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from vue_rag.backend.contracts import SourceSummary


def feedback_keyboard(request_id: str) -> InlineKeyboardMarkup:
    buttons = [
        InlineKeyboardButton(
            text=str(rating), callback_data=f"rate:{request_id}:{rating}"
        )
        for rating in range(1, 6)
    ]
    buttons.append(
        InlineKeyboardButton(text="Пропустить", callback_data=f"skip:{request_id}")
    )
    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def comment_keyboard(request_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Без комментария", callback_data=f"comment-skip:{request_id}"
                ),
                InlineKeyboardButton(
                    text="Отменить", callback_data=f"comment-cancel:{request_id}"
                ),
            ]
        ]
    )


def profile_keyboard(profile_ids: tuple[str, ...]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=item, callback_data=f"profile:{item}")]
            for item in profile_ids
        ]
    )


def answer_keyboard(
    request_id: str,
    sources: tuple[SourceSummary, ...],
    bundle_token: str | None,
    *,
    include_feedback: bool = True,
) -> InlineKeyboardMarkup | None:
    source_buttons = (
        [
            InlineKeyboardButton(
                text=source.label,
                callback_data=f"source:{bundle_token}:{source.ordinal}",
            )
            for source in sources
        ]
        if bundle_token is not None
        else []
    )
    source_rows = [
        source_buttons[index : index + 4] for index in range(0, len(source_buttons), 4)
    ]
    rows = list(source_rows)
    if include_feedback:
        rows.append(feedback_keyboard(request_id).inline_keyboard[0])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def source_url_keyboard(url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Открыть источник", url=url)]]
    )
