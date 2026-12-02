# Tasks

## 1. Backend citation contract

- [x] 1.1 Расширить `Citation`/`SourceSummary` typed metadata полями ordinal, label, source kind, external ID, subject kind/ID, position, scope и bounded excerpt; проверить strict Pydantic construction в свежем interpreter.
- [x] 1.2 Реализовать детерминированное преобразование validated numeric citations в `[D-N]`, `[F-N]` и `[O-N]` с повторным использованием label; проверить rendering tests для смешанных, повторных и невалидных citations.
- [x] 1.3 Формировать `MessageResponse.sources` только из процитированного evidence в порядке первого появления и обрезать excerpt до 3,000 символов; проверить backend service/contract tests.
- [x] 1.4 Укладывать в prompt relevance-ordered prefix только целых evidence и возвращать insufficient evidence, если ни один item не помещается; не превращать punctuation-sensitive retrieval в HTTP 503.

## 2. Telegram debug configuration and state

- [x] 2.1 Добавить strict `MVP_V2_TELEGRAM_DEBUG_SOURCES` и bounded `MVP_V2_TELEGRAM_SOURCE_TTL_SECONDS` с безопасными defaults; проверить config tests для valid/invalid значений.
- [x] 2.2 Добавить typed Redis source bundle state, привязанный к user ID и случайному bounded token, с TTL и без evidence в callback payload; проверить round-trip, expiration и isolation tests.

## 3. Telegram source interaction

- [x] 3.1 Расширить keyboard builder source-кнопками `D-N`/`F-N` и объединить их с feedback controls, сохранив прежний keyboard при выключенном debug mode; проверить keyboard structure и callback length tests.
- [x] 3.2 Добавить bounded plain-text renderer source details и разрешать URL-кнопку только для безопасного абсолютного HTTP(S) URL без credentials; проверить escaping, truncation и unsafe URL tests.
- [x] 3.3 Добавить source callback handler до generic handlers с allowlist, user-bound state lookup, expiration response и audit без evidence text; проверить allowed, forbidden, expired и Redis-error controller tests.
- [x] 3.4 При успешном ответе сохранять source bundle и отправлять combined keyboard только в debug mode; проверить, что normal mode не пишет source state, а feedback продолжает работать в обоих режимах.
- [x] 3.5 Добавить configured plain-text support contact для ответа без cited sources и не добавлять его к подтверждённым ответам; проверить свежую runtime-конфигурацию без создания нового test case.
- [x] 3.6 Удалять processing notice после готового ответа или terminal error, не скрывая результат при ошибке Telegram delete; новый test case не создавать по решению пользователя.
- [x] 3.7 Делить длинный Telegram-ответ по paragraph/citation boundaries, показывать per-part source buttons и feedback только в последней части.
- [x] 3.8 Рендерить safe source URL короткой HTML-ссылкой на typed label, не создавать ссылку при пустом/unsafe URL и один раз повторять только connection-establishment failure.
- [x] 3.9 Добавить bounded Telegram backend timeout с default 180 секунд, чтобы slow primary-to-fallback generation не отображался как недоступность backend.

## 4. Integration verification

- [x] 4.1 Обновить backend/Telegram client contract tests для расширенного `MessageResponse` и проверить атомарную совместимость сервисов.
- [x] 4.2 Запустить backend и Telegram test suites, mypy изменённых модулей и `git diff --check`; все команды должны завершиться с кодом 0 в защищённом external project environment.
- [x] 4.3 В свежем runtime выполнить end-to-end smoke с debug mode: получить смешанный ответ с `[D-1]`/`[F-2]`, открыть обе source buttons, увидеть document/chunk metadata и убедиться, что feedback controls остаются рабочими.
