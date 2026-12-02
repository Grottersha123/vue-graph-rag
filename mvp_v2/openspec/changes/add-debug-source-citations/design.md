# Design

## Context

См. `proposal.md` — Why. Сейчас LLM цитирует evidence числовыми токенами, backend превращает их в Markdown links, а `MessageResponse.sources` содержит сокращённые сведения обо всём evidence. Telegram adapter отправляет только `answer` и feedback keyboard. `Evidence` уже несёт `external_id`, `source_kind`, subject ID, document metadata, position, scope и text, поэтому новый retrieval или отдельная debug DB не нужны.

Telegram callback data ограничен 64 байтами, текст сообщения — 4096 символами. Source details могут содержать внутренние данные и должны быть доступны только разрешённому пользователю без публичного debug endpoint.

## Goals / Non-Goals

**Goals:**

- Сохранить строгую машинную проверку citations и дать человеку короткие typed labels `[D-N]` / `[F-N]`.
- Показывать cited document/chunk metadata по клику в Telegram debug mode.
- Не публиковать evidence через открытый HTTP endpoint и не помещать его в callback payload или audit logs.
- Ограничить размер и время жизни debug state.

**Non-Goals:**

- Поиск или повторная генерация ответа при открытии источника.
- Публичный web viewer для FAQ и локальных файлов.
- Изменение retrieval ranking, Ladybug schema или production DB.
- Показ непроцитированного evidence.

## Decisions

### 1. Typed label создаётся детерминированно после generation

LLM продолжает использовать evidence ordinals существующего prompt contract. Backend валидирует номера, оставляет только впервые встреченные distinct citations и присваивает глобальный ordinal по порядку первого появления. Prefix берётся из `Evidence.source_kind`: `documentation → D`, `faq → F`, остальное → `O`. Поэтому последовательность может быть `[D-1]`, `[F-2]`, `[D-3]`, как выбрано пользователем.

Альтернатива — просить LLM сразу генерировать `D/F` labels — отклонена: модель может перепутать тип или номер, а judge-прогоны уже показали нестабильность произвольных citation formats.

### 2. API возвращает только cited source summaries

`MessageResponse.sources` строится из validated `ChatAnswer.citations` и соответствующего `Evidence`, а не из всего retrieval evidence. `SourceSummary` расширяется ordinal/label, `source_kind`, `external_id`, subject kind/ID, chunk position, context scope и bounded excerpt. Backend обрезает excerpt до 3,000 Unicode characters до сериализации.

Альтернатива — вернуть всё evidence и фильтровать в Telegram — отклонена: adapter не должен повторять citation semantics и получал бы лишние внутренние данные.

### 3. Debug state хранится в Redis на Telegram-границе

При `MVP_V2_TELEGRAM_DEBUG_SOURCES=true` adapter сохраняет tuple source summaries под ключом, связанным с Telegram user ID и случайным bundle token. TTL задаётся bounded настройкой `MVP_V2_TELEGRAM_SOURCE_TTL_SECONDS` с default 900 секунд. Callback имеет вид `source:<32-hex-token>:<ordinal>` и гарантированно укладывается в 64 байта. Evidence, URL, title и backend token в callback отсутствуют.

Альтернатива — endpoint `GET /debug/evidence/...` — отклонена: потребовался бы публично достижимый URL и отдельная схема авторизации для клика из Telegram.

### 4. Source controls объединяются с feedback keyboard

Один Telegram message может иметь один `reply_markup`, поэтому builder создаёт source rows, затем существующую feedback row. При выключенном debug mode builder возвращает прежнюю feedback keyboard. Source callback handler проверяет allowlist и user-bound Redis state до рендера.

### 5. Detail message рендерится без model calls

Detail renderer формирует bounded plain-text сообщение из validated `SourceSummary`: label, kind, title/IDs, position, scope, score и excerpt. Заголовки нормализуются в одну строку; итог ограничивается Telegram message limit с запасом. URL-кнопка создаётся только для абсолютного HTTP(S) URL без credentials. Для FAQ без URL показывается только callback detail.

Audit фиксирует действие и идентификаторы correlation, но не пишет evidence excerpt.

## Risks / Trade-offs

- [API contract расширяется обязательными полями] → backend и Telegram собираются из одного image и разворачиваются атомарно; debug feature по умолчанию выключена.
- [Redis недоступен после отправки ответа] → сам ответ и feedback остаются доступны, source controls отвечают безопасной ошибкой без повторного RAG.
- [Excerpt может не содержать весь документ] → показывается точный bounded context, использованный ответом, с document/chunk IDs и URL при наличии.
- [Source URL может быть локальным или небезопасной схемы] → URL button разрешается только для проверенного HTTP(S), остальные URL остаются текстовой metadata без клика.
- [Много источников перегружает keyboard] → buttons создаются только для cited sources и раскладываются bounded rows; максимальное число уже ограничено citation/evidence contract.

## Migration Plan

1. Расширить DTO и backend response, обновить Telegram client contract в том же release.
2. Добавить typed rendering и tests при выключенном debug mode.
3. Добавить Redis source state, callbacks и keyboard composition; оставить `MVP_V2_TELEGRAM_DEBUG_SOURCES=false` по умолчанию.
4. Развернуть backend и Telegram атомарно, проверить обычный ответ и feedback.
5. Включить debug mode в локальном production environment и пересоздать Telegram container.
6. Для rollback выключить debug mode; при необходимости откатить общий image. Redis keys истекут по TTL и не требуют миграции.
