# Spec Delta

## Purpose

Определяет безопасную и повторяемую доставку приложения на Ubuntu через SSH/rsync с запуском через Podman Compose, проверками до и после deploy и без зависимости от systemd.

## ADDED Requirements

### Requirement: Deployment uses an isolated release

The deployment operation SHALL transfer code into a new versioned remote release directory and SHALL NOT modify the active release until transfer and integrity checks succeed.

#### Scenario: Successful code transfer
- **WHEN** rsync completes and remote checksum/allowlist checks pass
- **THEN** новый release становится доступным для активации, а текущий active release остаётся неизменным до health-gated switch

### Requirement: Deployment excludes local sensitive and transient files

The transfer SHALL exclude `.env`, secret values, virtual environments, logs, caches, debug artifacts and host-owned runtime directories unless an explicit separate artifact operation allows a ready database.

#### Scenario: Dry-run inspection
- **WHEN** оператор запускает deploy в dry-run mode
- **THEN** показывается список разрешённых путей и исключений без передачи секретного содержимого и без изменения сервера

### Requirement: Podman Compose lifecycle is explicit

The deployment SHALL validate Podman and Compose availability, apply the selected release through Compose and SHALL NOT require systemd.

#### Scenario: Missing Podman
- **WHEN** remote preflight не находит Podman/Compose
- **THEN** deployment останавливается до передачи или активации release с actionable error

### Requirement: Remote Ollama origin is explicitly authorized

The deployment SHALL allow an Ollama service on another server only when its
hostname is explicitly listed in `MVP_V2_OLLAMA_ALLOWED_LAN_HOSTS`. An explicitly
allowed hostname MAY resolve to public or private non-loopback unicast addresses;
DNS resolution SHALL remain pinned for the request transport.

#### Scenario: Ollama работает на другом сервере
- **WHEN** production config задаёт remote Ollama URL и явно разрешает его hostname
- **THEN** backend запускается с public или private remote address
- **AND** неразрешённые hosts и loopback rebinding остаются отклонёнными

### Requirement: Health check gates activation

The deployment SHALL run a bounded post-start health check and SHALL report container status and failure reason without exposing secrets.

#### Scenario: Health check fails
- **WHEN** `/health` не становится ready в заданный timeout
- **THEN** запуск считается неуспешным, previous deployment автоматически восстанавливается и его `/health` проверяется повторно

### Requirement: Gateway logs persist in an operator-visible host directory

Compose SHALL bind the backend and Telegram gateway log directory to
`MVP_V2_GATEWAY_LOG_HOST_PATH`. Local deployment SHALL default to
`runtime/logs/gateway`, and Ubuntu deployment SHALL bind to
`<remote-root>/logs/gateway`. Every release eligible for deployment or rollback
SHALL define exactly one parameterized bind for `/var/lib/mvp-v2/gateway-logs`;
the deployment command SHALL supply its host source. An external override MUST
NOT add a second bind to the same target because `podman-compose 1.0.6` merges
volume lists instead of replacing them.
The runtime release archive SHALL NOT contain or transfer existing logs.

#### Scenario: Local Compose сохраняет audit logs
- **WHEN** backend or Telegram writes a gateway JSONL event
- **THEN** the event persists under `runtime/logs/gateway` on the host

#### Scenario: Ubuntu release переключается
- **WHEN** deployment activates or rolls back to a release satisfying the parameterized bind contract
- **THEN** both services continue writing to `<remote-root>/logs/gateway` through exactly one bind
- **AND** release rollback does not delete or replace existing logs
