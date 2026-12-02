# Spec Delta

## ADDED Requirements

### Requirement: Backend returns typed cited sources

Backend SHALL assign each distinct cited evidence source one global ordinal in order of first citation, render the visible token as `[D-N]` for `documentation`, `[F-N]` for `faq`, and `[O-N]` for any other source kind, and return only cited sources in the same order. Repeated citations to the same evidence SHALL reuse the same typed token.

#### Scenario: Ответ использует документацию и FAQ
- **WHEN** generated answer first cites documentation and then FAQ
- **THEN** backend renders the citations as `[D-1]` and `[F-2]`
- **AND** response sources contain those two cited sources in ordinal order

#### Scenario: Источник цитируется повторно
- **WHEN** generated answer cites the same evidence more than once
- **THEN** every occurrence uses the same typed token
- **AND** response sources contain one entry for that evidence

#### Scenario: Модель ссылается на несуществующее evidence
- **WHEN** generated answer contains a citation outside the retrieved evidence set
- **THEN** backend rejects the generated answer through the existing safe generation-error path

### Requirement: Backend exposes bounded source diagnostics

Each cited source in `POST /v1/messages` response SHALL include its ordinal, typed label, source kind, stable external ID when present, document ID and title, evidence subject kind and ID, matched chunk position when applicable, context scope, score, source URL, and a bounded evidence excerpt. The excerpt SHALL NOT exceed 3,000 Unicode characters.

#### Scenario: Процитирован chunk документации
- **WHEN** answer cites a documentation chunk
- **THEN** source summary identifies the documentation type, document, chunk, position, score and bounded excerpt

#### Scenario: Процитирован FAQ
- **WHEN** answer cites curated FAQ evidence
- **THEN** source summary identifies the FAQ type, `faq:` external ID, document, chunk and bounded excerpt

#### Scenario: Evidence содержит длинный текст
- **WHEN** cited evidence text exceeds 3,000 Unicode characters
- **THEN** backend truncates only the diagnostic excerpt without changing the generated answer or stable IDs

### Requirement: Prompt evidence budget preserves complete ranked evidence

Backend SHALL select a relevance-ordered prefix of complete evidence items whose
combined text fits the configured evidence budget and whose rendered initial and
citation-retry prompts fit the total prompt budget. An oversized lower-ranked item
SHALL NOT turn a valid user question into HTTP 503. If no complete evidence item
fits, backend SHALL return the normal insufficient-evidence answer.

#### Scenario: Retrieved evidence превышает prompt budget
- **WHEN** ranked evidence texts together exceed the configured character budget
- **THEN** backend keeps the highest-ranked complete prefix that fits
- **AND** generation proceeds with citation numbering for that selected prefix

#### Scenario: Первый evidence не помещается целиком
- **WHEN** the highest-ranked evidence item alone exceeds the budget
- **THEN** backend returns the insufficient-evidence answer
- **AND** it does not expose an internal `ChatError` as service unavailability
