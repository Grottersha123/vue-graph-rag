# Spec Delta

## ADDED Requirements

### Requirement: Telegram debug source mode is explicit and bounded

Telegram adapter SHALL read a strict boolean debug-source setting that defaults to disabled. When disabled, adapter SHALL preserve the normal answer and feedback behavior and SHALL NOT persist source diagnostics. When enabled, adapter SHALL persist only the current response source summaries in Redis with a finite TTL.

#### Scenario: Debug source mode отключён
- **WHEN** adapter sends a successful answer with debug-source mode disabled
- **THEN** it shows no source-detail controls
- **AND** it does not persist source summaries for callbacks

#### Scenario: Debug source mode включён
- **WHEN** adapter sends a successful answer with debug-source mode enabled
- **THEN** it stores bounded source summaries with a finite TTL
- **AND** source controls and existing feedback controls are available in the same answer keyboard

#### Scenario: Значение настройки невалидно
- **WHEN** debug-source setting is neither an accepted true value nor an accepted false value
- **THEN** Telegram adapter startup fails with a safe configuration error

### Requirement: Telegram exposes typed source buttons

In debug-source mode Telegram adapter SHALL show one callback button per cited source using the backend-provided typed label such as `D-1` or `F-2`. Callback data SHALL contain only bounded identifiers and SHALL NOT contain evidence text, source URLs, secrets, or user-provided titles.

#### Scenario: Ответ содержит DOC и FAQ
- **WHEN** backend response contains labels `D-1` and `F-2`
- **THEN** Telegram answer keyboard contains source buttons `D-1` and `F-2` in source order

#### Scenario: Callback payload формируется
- **WHEN** adapter creates a source button
- **THEN** its callback data fits Telegram limits and contains a request reference and source ordinal only

### Requirement: Telegram shows document and chunk diagnostics

When an allowed user selects a non-expired source button, Telegram adapter SHALL show the typed label, source kind, document title and ID, external ID when present, evidence subject kind and ID, chunk position when present, context scope, score, and bounded evidence excerpt. If the source has an authorized HTTP(S) URL, adapter SHALL also show an URL button to the original document.

#### Scenario: Пользователь открывает FAQ source
- **WHEN** allowed user selects an `F-N` button before its TTL expires
- **THEN** adapter shows FAQ, document and chunk metadata plus the bounded excerpt
- **AND** it does not invent an external URL when none exists

#### Scenario: Пользователь открывает documentation source
- **WHEN** allowed user selects a `D-N` button whose source has a valid HTTP(S) URL
- **THEN** adapter shows document and chunk metadata
- **AND** it includes an URL button for the original document

#### Scenario: Source state истёк
- **WHEN** source callback references missing or expired state
- **THEN** adapter answers with a short expiration notice
- **AND** it does not call the RAG pipeline again

#### Scenario: Неавторизованный пользователь вызывает callback
- **WHEN** a user outside the allowlist sends a source callback
- **THEN** adapter denies access without returning source metadata

### Requirement: Insufficient RAG answer points to configured support

Telegram adapter SHALL append a bounded plain-text support contact from
`MVP_V2_TELEGRAM_SUPPORT_CONTACT` when the backend response contains no cited
sources. Responses with cited sources SHALL NOT include this support fallback.

#### Scenario: RAG не нашёл подтверждённый ответ
- **WHEN** backend returns an answer with an empty `sources` collection
- **THEN** Telegram tells the user to contact the configured support contact
- **AND** the contact is read from environment rather than embedded in the controller

#### Scenario: RAG вернул подтверждённый ответ
- **WHEN** backend returns one or more cited sources
- **THEN** Telegram sends the answer without the support fallback

### Requirement: Telegram processing notice is temporary

Telegram adapter SHALL send a processing notice before a new RAG request and
SHALL delete that notice after the final answer or terminal service-error message
is ready. Failure to delete the notice SHALL NOT replace or hide the final answer.

#### Scenario: RAG ответ готов
- **WHEN** Telegram successfully sends the final RAG answer
- **THEN** it deletes the corresponding processing notice

#### Scenario: Удаление уведомления не удалось
- **WHEN** Telegram API rejects deletion of the processing notice
- **THEN** the final answer remains delivered
- **AND** adapter records a safe warning without sending a false service error

### Requirement: Long Telegram answers are delivered by evidence-aware parts

Telegram adapter SHALL keep each delivered message below the Telegram text limit,
prefer paragraph and citation boundaries, and associate each part only with the
source buttons cited by that part. Feedback controls SHALL appear only on the final
part.

#### Scenario: Ответ превышает Telegram limit
- **WHEN** a rendered answer is longer than the bounded Telegram part size
- **THEN** adapter sends all parts in order without losing text
- **AND** each part exposes only its cited source buttons
- **AND** the final part exposes feedback controls

### Requirement: Telegram renders safe compact citation links

Telegram adapter SHALL render an authorized cited source URL as a compact clickable
`D-N`, `F-N`, or `O-N` label using escaped Telegram HTML. When the source URL is
missing or unsafe, adapter SHALL show a plain citation label and SHALL NOT attach a
link.

#### Scenario: Source URL доступен
- **WHEN** a citation has an authorized absolute HTTP(S) source URL
- **THEN** Telegram shows the typed label as compact clickable text instead of the raw URL

#### Scenario: Source URL отсутствует
- **WHEN** a citation has no authorized source URL
- **THEN** Telegram shows a plain typed label without a URL entity

### Requirement: Telegram retries only safe connection establishment failures

Telegram adapter SHALL retry a local backend request at most once after a connection
error that occurs before a connection is established. It SHALL NOT retry HTTP status,
read-timeout, or response-validation failures.

#### Scenario: Backend запускается одновременно с Telegram
- **WHEN** the first local connection attempt fails before request delivery
- **THEN** adapter waits for a short bounded interval and retries once

### Requirement: Telegram waits for bounded slow generation

Telegram adapter SHALL use a configurable bounded backend request timeout with a
180-second default so a valid primary-to-fallback generation can complete without
being reported as temporary backend unavailability.

#### Scenario: Fallback generation completes after the old timeout
- **WHEN** backend returns a valid answer after 60 seconds but within the configured timeout
- **THEN** Telegram delivers the answer instead of reporting temporary unavailability
