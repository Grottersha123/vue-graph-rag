# Tasks

## 1. Deployment contract and allowlist

- [x] 1.1 Создать deploy script с SSH host/user/remote root/release id options и проверить help/preflight без network side effects.
- [x] 1.2 Задать rsync allowlist и exclusions для `.env`, secrets, `.venv`, logs, caches и runtime debug; проверить dry-run output.
- [x] 1.3 Добавить remote path safety checks, temporary upload directories и atomic release activation; проверить отказ на опасных paths.

## 2. Ready database and secrets

- [x] 2.1 Реализовать отдельную передачу `secrets/gateway_token` и `secrets/telegram_bot_token` с chmod/stat/symlink checks; проверить redaction.
- [x] 2.2 Реализовать передачу готовой database в temporary artifact, checksum/manifest verification и read-only activation; проверить несовпадение checksum.
- [x] 2.3 Добавить backup/retention и verified rollback для release/database/secret set; проверить automatic recovery health и восстановление исходных pointers при failed manual rollback.
- [x] 2.4 Поддержать временный mode-`0600` production env с direct Selora key только для backend, сохраняя Ollama fallback; `.env` передавать отдельно от release и не выводить в logs.

## 3. Podman deployment

- [x] 3.1 Добавить remote preflight для Ubuntu, Podman и Podman Compose без systemd, а также explicit allowlist для Ollama на другом сервере; проверить actionable errors и remote public/private resolution.
- [x] 3.2 Автоматически создавать remote layout, атомарно обновлять mode-`0600` production env из локального `.env` и запускать Compose с явными database/secrets paths; `.env` не включать в release/logs.
- [x] 3.3 Добавить bounded health-check и container status report; проверить rollback при неготовом `/health`.
- [x] 3.4 Сохранять backend/Telegram JSONL logs через host bind в `runtime/logs/gateway` локально и `<remote-root>/logs/gateway` на Ubuntu, независимо от release activation/rollback.

## 4. Documentation and verification

- [x] 4.1 Описать one-time remote directory setup, dry-run, deploy, database migration и rollback короткими copy-paste-ready командами.
- [x] 4.2 Добавить deployment security audit и проверки отсутствия secret values в git diff, archive и logs.
- [ ] 4.3 Выполнить shell/static checks, `git diff --check` и отдельно подтвердить, что production server не изменялся во время dry-run.
