# Spec Delta

## Purpose

Определяет раздельную передачу production secret files и готовой database на сервер с checksum, правами, backup и rollback без публикации секретов в git или логах.

## ADDED Requirements

### Requirement: Production secrets are transferred separately

The deployment SHALL transfer `secrets/gateway_token` and `secrets/telegram_bot_token` separately from the code release, require regular non-symlink files with mode `0600`, and MUST NOT print their values. The two files SHALL be activated as one versioned secret set through an atomic `current-secrets` pointer. In the temporary MVP mode, every deploy SHALL atomically copy the local `.env` separately as mode-`0600` server-side `production.env`; it SHALL remain excluded from the release payload and logs. Deploy SHALL create a missing safe remote layout automatically.

#### Scenario: Secret transfer validation
- **WHEN** два secret file переданы на Ubuntu
- **THEN** remote checks подтверждают non-empty regular files, безопасные permissions и отсутствие значений в command output/logs

#### Scenario: Selora primary with Ollama fallback
- **WHEN** mode-`0600` production environment содержит Selora URL/model/key и remote Ollama configuration
- **THEN** backend получает direct Selora key, использует Selora как primary и сохраняет Ollama как fallback, а Telegram не получает Selora key

### Requirement: Ready database is migrated atomically

The migration SHALL transfer the ready database to a temporary remote artifact, verify its checksum and compatibility metadata, and atomically activate it only after validation.

#### Scenario: Database replacement
- **WHEN** готовая database успешно передана и checksum совпал
- **THEN** текущая database сохраняется как backup, новая database активируется read-only для Compose, а неполный temporary artifact не используется

### Requirement: Database rollback is available

The operation SHALL preserve the previous active database, release, versioned secret set and mode-`0600` production environment long enough to restore them after a failed startup or health check. Automatic rollback SHALL restore the complete set and verify the recovered stack health. Failed manual rollback SHALL restore and health-check the complete deployment that was active before the rollback command.

#### Scenario: Rollback after failure
- **WHEN** новый код, database или secret set не проходит health-check
- **THEN** активные pointers и production env возвращаются к backup release/database/secret set/env и recovered stack проходит bounded health-check

#### Scenario: Manual rollback target fails
- **WHEN** выбранный previous deployment не запускается или не проходит health-check
- **THEN** исходные release/database/secret pointers и production env восстанавливаются и исходный stack повторно проверяется
