# Design

## Context

Проект уже использует Podman Compose, отдельные volumes для logs и bind-mounted read-only databases. SSH к серверу настроен. Целевая migration переносит готовую database, а не пересобирает её на сервере; systemd не используется.

## Goals / Non-Goals

**Goals:**
- Один copy-paste-ready сценарий preflight → transfer → backup → activate → health-check.
- Rsync с исключениями и dry-run, повторяемый для одинакового release.
- Разделение release payload, готовой database и secret files.
- Безопасный rollback без удаления единственной рабочей копии.

**Non-Goals:**
- Не коммитить `.env`, token values, private keys или production database в git.
- Не передавать host SSH keys и не выполнять команды через root без явной настройки.
- Не добавлять systemd, Kubernetes, registry или автоматическую пересборку database на сервере.

## Decisions

### Rsync over SSH

Локальный скрипт получает `DEPLOY_HOST`, `DEPLOY_USER` и remote root из environment/CLI, выполняет SSH preflight и `rsync --archive --delete` только по allowlist. `--delete` разрешён только внутри выделенного release directory, не в home и не в database backup root.

### Версионированные releases

Каждый запуск получает release id из commit SHA или UTC timestamp. Код передаётся в новый remote release directory, database — в отдельный artifact path, затем Compose получает явные symlink/path values. Переключение активного release выполняется только после успешного rsync и проверки файлов.

### Secrets separately

`gateway_token` и `telegram_bot_token` передаются отдельными `rsync` операциями во временный versioned set под remote `secrets/versions/`. Скрипт проверяет regular file, отсутствие symlink, non-empty content и mode `0600`; значения никогда не выводятся. Оба файла переключаются одним `current-secrets` pointer и откатываются вместе с release/database. Для временного MVP-режима каждый deploy атомарно копирует локальный `.env` как mode-`0600` server-side `production.env`; он не входит в release payload. Selora key передаётся direct environment только backend, а Ollama configuration сохраняется как fallback. Deploy автоматически создаёт отсутствующий безопасный remote layout; повторные deploy получают уникальный timestamped release id.

### Ready database migration

Готовая database передаётся в отдельный temporary path, проверяется размер и checksum, затем атомарно переименовывается в versioned database artifact. Перед заменой сохраняется backup текущего artifact. Compose монтирует активную database read-only.

### Verification and rollback

До остановки старого stack выполняются Podman/Compose checks. После запуска проверяются container status и `/health` с bounded timeout. При провале deployment release, database и secret pointers вместе с production env возвращаются к предыдущим значениям, затем recovered stack обязан пройти отдельный bounded health-check. При провале manual rollback исходные pointers и production env также восстанавливаются и проверяются. Старые backups удаляются только отдельной retention operation.

## Risks / Trade-offs

- [Risk] Прерывание rsync оставит неполный artifact → Mitigation: temporary remote path и atomic rename.
- [Risk] Неверный remote path с `--delete` удалит данные → Mitigation: allowlist, path safety checks и dry-run по умолчанию для первого запуска.
- [Risk] Database несовместима с кодом → Mitigation: manifest/checksum/version compatibility preflight и rollback.
- [Risk] Secret permissions изменятся после копирования → Mitigation: remote chmod/stat check до старта Compose.
- [Risk] Временный `production.env` содержит Selora key → Mitigation: отдельная SSH-передача, mode `0600`, исключение из release/logs; после стабилизации заменить dedicated secret file.

## Migration Plan

1. Один раз подготовить remote directories и проверить Podman/Compose.
2. Запустить dry-run без изменения сервера.
3. Передать release, готовую database и secrets в temporary paths.
4. Проверить checksums, права и Compose config.
5. Создать backup, активировать release и запустить `podman compose up -d`.
6. Выполнить health-check; при ошибке запустить rollback к предыдущему release.

## Open Questions

Нет: выбран rsync over SSH, готовая database, Podman и отсутствие systemd.
