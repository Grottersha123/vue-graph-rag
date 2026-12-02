# Proposal

## Why

Текущие числовые citations вида `[1]` и `[8]` не показывают пользователю, относится источник к документации или FAQ, а Telegram adapter не даёт открыть сведения о документе и найденном chunk. Для отладки RAG нужен понятный, детерминированный формат ссылок и безопасный просмотр evidence прямо в Telegram.

## What Changes

- Backend детерминированно отображает citations в единой последовательности как `[D-N]` для официальной документации и `[F-N]` для curated FAQ; для неизвестного типа используется `[O-N]`.
- `POST /v1/messages` возвращает только процитированные источники в порядке первого появления и добавляет к каждому тип источника, внешний ID, document ID, chunk/asset ID, позицию, scope и ограниченный текст evidence.
- Telegram debug-режим включается явной конфигурацией и сохраняет bounded source details в Redis с TTL, не помещая evidence в callback data.
- Под ответом Telegram показывает кнопки `D-N` и `F-N`; нажатие открывает тип, заголовок, document/chunk metadata, score и ограниченный фрагмент evidence.
- Для документации с безопасным HTTP(S) `source_url` detail-сообщение содержит URL-кнопку открытия исходного документа; FAQ без исходного URL остаётся доступен через detail callback.
- В обычном режиме Telegram не показывает debug source buttons и не сохраняет source details.

## Capabilities

### New Capabilities

Нет.

### Modified Capabilities

- `chat-gateway`: расширить контракт ответа и детерминированный citation rendering сведениями о типе и конкретном evidence subject.
- `telegram-polling-adapter`: добавить конфигурируемые debug source buttons и callback-просмотр document/chunk details.

## Impact

- Контракты и сервис backend: `application/dto/chat.py`, `application/rag/agent/answer_rendering.py`, `backend/contracts.py`, `backend/service.py`.
- Telegram adapter: config, Redis state, controller, keyboards и callback handlers.
- API `MessageResponse.sources` получает новые обязательные поля; внутренний Telegram client должен обновляться атомарно с backend.
- Потребуются contract, rendering, backend service и Telegram controller tests, включая ограничения Telegram callback/message size и безопасную обработку URL.
- Новых внешних библиотек не требуется.
