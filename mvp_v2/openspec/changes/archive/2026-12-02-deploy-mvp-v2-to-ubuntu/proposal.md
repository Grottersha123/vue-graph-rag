# Proposal

## Why

Для запуска `mvp_v2` на Ubuntu нужен повторяемый способ доставить код и готовую Ladybug database на сервер `zeroai-a9` через уже настроенный SSH. Ручная пересылка файлов создаёт риск отправить `.env`, секреты, логи или локальное окружение, а также усложняет проверку, rollback и health-check.

## What Changes

- Добавить deploy script с `rsync` поверх SSH для Ubuntu-сервера и Podman Compose.
- Доставлять только разрешённый source/archive и готовую database; исключать `.env`, `secrets`, `.venv`, логи, caches и локальные debug artifacts.
- Передавать `secrets/gateway_token` и `secrets/telegram_bot_token` отдельными защищёнными файлами с проверкой прав и без печати содержимого.
- Добавить dry-run, preflight, backup текущей production database, атомарную активацию release и rollback к предыдущей версии.
- Проверять Podman, Compose, свободное место, целевые пути, health endpoint и статус контейнеров после deploy.
- Не использовать systemd; управление жизненным циклом выполняется через Podman Compose.

## Capabilities

### New Capabilities

- `ubuntu-rsync-deployment`: повторяемая доставка кода и готовой database на Ubuntu через SSH/rsync и Podman Compose.
- `production-secrets-and-database-migration`: отдельная безопасная передача secret files и готовой database с backup/rollback.

### Modified Capabilities

Нет.

## Impact

Затрагиваются deployment scripts, Compose deployment configuration, `.gitignore`/release allowlist, runtime database paths и эксплуатационная документация. Нужны SSH host/user/path settings без секретов в репозитории. Скрипт не должен изменять host-owned virtual environments и не должен отправлять `.env` в общий release.
