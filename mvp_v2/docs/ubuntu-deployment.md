# Развёртывание MVP v2 на Ubuntu

Скрипт `scripts/deploy_ubuntu.sh` доставляет versioned release и готовую
LadybugDB на `zeroai-a9` через SSH/rsync. Каждый `deploy` сам создаёт безопасный
remote layout, атомарно обновляет mode-`0600` `config/production.env` из текущего
локального `.env` и передаёт два file secrets. `.env` не входит в versioned
release, Git или command output.

## Автоматическая подготовка сервера

Ручные `ssh`, `scp`, создание каталогов и загрузка `.env` не нужны. Первый
`deploy` создаёт `/home/zeroai/prod/mvp-v2`, последующие deploy обновляют
`production.env`. Старые versioned artifacts сохраняются для rollback.

Перед deploy убедитесь, что URL Ollama в `.env` доступен с Ubuntu server.
На сервере должны быть
Ubuntu, `podman`, `podman-compose`, `rsync`, `curl`, `flock`, `python3` и не
менее 1 GiB свободного места. Systemd не используется.

Backend и Telegram автоматически сохраняют JSONL logs в
`/home/zeroai/prod/mvp-v2/logs/gateway`. Локальный Compose сохраняет те же logs в
`runtime/logs/gateway`; путь можно изменить через
`MVP_V2_GATEWAY_LOG_HOST_PATH`. Deploy и rollback принимают releases с этим
parameterized bind contract; external override не дублирует mount target.

Локально должны существовать два non-empty mode-`0600` файла:
`secrets/gateway_token` и `secrets/telegram_bot_token`. Deploy передаёт их
отдельно от release, проверяет тип/permissions и никогда не печатает содержимое.
Локальный `.env` также обязан иметь mode `0600`; Selora key передаётся только
backend через автоматически обновляемый mode-`0600` `production.env`.

## Preflight и dry-run

Preflight выполняет только read-only SSH probes:

```console
./scripts/deploy_ubuntu.sh preflight
```

Dry-run показывает release allowlist, exclusions и rsync changes. Он не создаёт
удалённые каталоги, не передаёт secrets и не меняет production server:

```console
./scripts/deploy_ubuntu.sh dry-run --database runtime/databases/onboarding-faq-rag-metadata.lbdb
```

Проверьте, что вывод содержит только `Containerfile`, `docker-compose.yml`,
`pyproject.toml`, `uv.lock`, `README.md`, `src/` и выбранную `.lbdb`.

## Deploy и migration database

Следующая команда создаёт remote layout, атомарно загружает текущий `.env`,
создаёт release id из текущего commit, передаёт код, database и два secret files,
проверяет checksums, атомарно переключает pointers,
запускает Podman Compose с project name `mvp_v2` и ждёт `/health`:

```console
./scripts/deploy_ubuntu.sh deploy --database runtime/databases/onboarding-faq-rag-metadata.lbdb
```

Backend публикуется только на `127.0.0.1:8010`; внутри Compose backend и
Telegram продолжают использовать container port `8000`.

Compose получает автоматически обновлённый server-side
`/home/zeroai/prod/mvp-v2/config/production.env`, явные database/secret paths и
read-only bind mount database. Локальный `.env` передаётся скриптом отдельно от
versioned release payload и никогда не печатается.

Release ID должен быть новым. Повторный deploy того же ID явно отклоняется, чтобы
не активировать старый каталог. Для осознанного повторного выпуска задайте новый
`--release-id`.

## Обновление secrets

Gateway/Telegram secrets обновляются локально, а затем передаются полным deploy
с новым release ID. Selora key обновляется в локальном `.env`; каждый deploy
сам атомарно загружает актуальный `.env` как `production.env`:

```console
bash -c 'umask 077; read -r -s -p "Telegram bot token: " token; printf "\n"; printf "%s" "$token" > secrets/telegram_bot_token'
(umask 077; openssl rand -base64 48 | tr -d '\n' > secrets/gateway_token)
chmod 600 secrets/gateway_token secrets/telegram_bot_token
./scripts/deploy_ubuntu.sh deploy --database runtime/databases/onboarding-faq-rag-metadata.lbdb
```

Два file secrets переключаются одним `current-secrets` pointer и откатываются
вместе с release/database при failed health-check. Новый Telegram token нужно
развернуть сразу после выпуска, потому что прежний token уже может стать
невалидным.

## Rollback и retention

При ошибке запуска или health-check deploy автоматически возвращает предыдущие
release/database/secret pointers и mode-`0600` production env, затем повторно
запускает старый stack. Ручной rollback транзакционно переключает тот же набор:

```console
./scripts/deploy_ubuntu.sh rollback
```

Deploy не удаляет старые рабочие artifacts. Явно сохранить пять последних:

```console
./scripts/deploy_ubuntu.sh prune --keep-releases 5
```

## Security audit

Перед production deploy:

```console
bash -n scripts/deploy_ubuntu.sh
git diff --check
git status --short
```

Также проверьте dry-run output. В release/archive/logs не должно быть `.env`,
`secrets/`, `.venv/`, `runtime/`, token values, caches или debug artifacts.
Deploy передаёт локальный `.env` отдельной атомарной операцией с mode `0600`;
он никогда не включается в rsync release payload и не печатается.
Не запускайте скрипт через `bash -x`: shell tracing может раскрыть локальные
пути и operational metadata. Скрипт не отключает SSH host-key verification и
не получает доступ к Podman socket из контейнера.

Факт отсутствия изменений на реальном production server подтверждается только
оператором после dry-run. Локальные fake-command tests подтверждают, что dry-run
не вызывает remote mutators, но не заменяют server-side audit.
