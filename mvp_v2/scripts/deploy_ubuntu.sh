#!/usr/bin/env bash
set -Eeuo pipefail

readonly SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
readonly PROJECT_ROOT="$(cd -- "${SCRIPT_DIR}/.." && pwd -P)"
readonly RELEASE_FILTER="${SCRIPT_DIR}/deploy/rsync-release.filter"
readonly REMOTE_ACTIVATE_SCRIPT="${SCRIPT_DIR}/deploy/remote_activate.sh"
readonly REMOTE_ROLLBACK_SCRIPT="${SCRIPT_DIR}/deploy/remote_rollback.sh"
readonly LOCAL_SECRETS_DIR="${MVP_V2_LOCAL_SECRETS_DIR:-$PROJECT_ROOT/secrets}"
LOCAL_ENV_FILE="${MVP_V2_LOCAL_ENV_FILE:-$PROJECT_ROOT/.env}"

COMMAND=""
DEPLOY_HOST="${DEPLOY_HOST:-zeroai-a9}"
DEPLOY_USER="${DEPLOY_USER:-zeroai}"
REMOTE_ROOT="${MVP_V2_REMOTE_ROOT:-/home/zeroai/prod/mvp-v2}"
RELEASE_ID="${MVP_V2_RELEASE_ID:-}"
DATABASE_PATH="${MVP_V2_DEPLOY_DATABASE:-}"
REMOTE_ENV_FILE="${MVP_V2_REMOTE_ENV_FILE:-}"
HEALTH_PORT="${MVP_V2_HEALTH_PORT:-8010}"
HEALTH_ATTEMPTS="${MVP_V2_HEALTH_ATTEMPTS:-30}"
KEEP_RELEASES="${MVP_V2_KEEP_RELEASES:-5}"

usage() {
    cat <<'USAGE'
Usage:
  scripts/deploy_ubuntu.sh preflight [options]
  scripts/deploy_ubuntu.sh dry-run --database PATH [options]
  scripts/deploy_ubuntu.sh deploy --database PATH [options]
  scripts/deploy_ubuntu.sh rollback [options]
  scripts/deploy_ubuntu.sh prune [options]

Options:
  --host HOST              SSH host (default: zeroai-a9)
  --user USER              SSH user (default: zeroai)
  --remote-root PATH       Safe absolute deployment root (default: /home/zeroai/prod/mvp-v2)
  --release-id ID          Versioned release id (default: git SHA plus UTC timestamp)
  --database PATH          Canonical *.lbdb directory to transfer
  --local-env-file PATH    Local .env uploaded on every deploy (default: project .env)
  --remote-env-file PATH   Remote Compose env target (default: <remote-root>/config/production.env)
  --health-port PORT       Remote loopback health port (default: 8010)
  --health-attempts COUNT  Bounded health attempts (default: 30)
  --keep-releases COUNT    Artifacts retained by explicit prune (default: 5)
  -h, --help               Show this help

Dry-run performs read-only SSH checks and rsync --dry-run only. It never uploads
secrets, creates remote paths, activates releases, or starts containers.
USAGE
}

fail() {
    printf 'deploy error: %s\n' "$1" >&2
    exit 1
}

require_value() {
    [[ $# -ge 2 && -n "$2" && "$2" != -* ]] || fail "$1 requires a value"
}

parse_args() {
    [[ $# -gt 0 ]] || { usage; exit 2; }
    case "$1" in
        -h|--help) usage; exit 0 ;;
        preflight|dry-run|deploy|rollback|prune) COMMAND="$1"; shift ;;
        *) fail "unknown command: $1" ;;
    esac
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --host) require_value "$@"; DEPLOY_HOST="$2"; shift 2 ;;
            --user) require_value "$@"; DEPLOY_USER="$2"; shift 2 ;;
            --remote-root) require_value "$@"; REMOTE_ROOT="$2"; shift 2 ;;
            --release-id) require_value "$@"; RELEASE_ID="$2"; shift 2 ;;
            --database) require_value "$@"; DATABASE_PATH="$2"; shift 2 ;;
            --local-env-file) require_value "$@"; LOCAL_ENV_FILE="$2"; shift 2 ;;
            --remote-env-file) require_value "$@"; REMOTE_ENV_FILE="$2"; shift 2 ;;
            --health-port) require_value "$@"; HEALTH_PORT="$2"; shift 2 ;;
            --health-attempts) require_value "$@"; HEALTH_ATTEMPTS="$2"; shift 2 ;;
            --keep-releases) require_value "$@"; KEEP_RELEASES="$2"; shift 2 ;;
            -h|--help) usage; exit 0 ;;
            *) fail "unknown option: $1" ;;
        esac
    done
}

validate_identifier() {
    local name="$1" value="$2"
    [[ "$value" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || fail "$name is unsafe"
}

validate_remote_path() {
    local name="$1" value="$2"
    [[ "$value" == /* && "$value" != "/" && "$value" != "/home" ]] \
        || fail "$name must be a dedicated absolute path"
    [[ "$value" =~ ^/[A-Za-z0-9._/-]+$ ]] \
        || fail "$name contains characters unsafe for remote shell transport"
    [[ "$value" != *".."* && "$value" != *"//"* \
        && "$value" != */./* && "$value" != */ ]] \
        || fail "$name contains unsafe path components"
}

validate_number() {
    local name="$1" value="$2" maximum="$3"
    [[ "$value" =~ ^[1-9][0-9]*$ ]] || fail "$name must be a positive integer"
    (( value <= maximum )) || fail "$name cannot exceed $maximum"
}

set_release_id() {
    if [[ -z "$RELEASE_ID" ]]; then
        local revision
        revision="$(git -C "$PROJECT_ROOT" rev-parse --short=12 HEAD 2>/dev/null \
            || printf 'release')"
        RELEASE_ID="${revision}-$(date -u +%Y%m%dT%H%M%SZ)"
    fi
    validate_identifier "release id" "$RELEASE_ID"
}

validate_common() {
    validate_identifier "SSH host" "$DEPLOY_HOST"
    validate_identifier "SSH user" "$DEPLOY_USER"
    validate_remote_path "remote root" "$REMOTE_ROOT"
    [[ -n "$REMOTE_ENV_FILE" ]] || REMOTE_ENV_FILE="$REMOTE_ROOT/config/production.env"
    validate_remote_path "remote env file" "$REMOTE_ENV_FILE"
    [[ "$REMOTE_ENV_FILE" == "$REMOTE_ROOT/config/production.env" ]] \
        || fail "remote env file must be <remote-root>/config/production.env"
    validate_number "health port" "$HEALTH_PORT" 65535
    validate_number "health attempts" "$HEALTH_ATTEMPTS" 120
    validate_number "keep releases" "$KEEP_RELEASES" 50
    set_release_id
    [[ -f "$RELEASE_FILTER" ]] || fail "release allowlist is missing"
    [[ -f "$REMOTE_ACTIVATE_SCRIPT" ]] || fail "remote activation script is missing"
    [[ -f "$REMOTE_ROLLBACK_SCRIPT" ]] || fail "remote rollback script is missing"
    command -v ssh >/dev/null || fail "ssh is required"
    command -v rsync >/dev/null || fail "rsync is required"
    command -v python3 >/dev/null || fail "python3 is required"
    if ! command -v sha256sum >/dev/null && ! command -v shasum >/dev/null; then
        fail "sha256sum or shasum is required"
    fi
}

sha256_file() {
    if command -v sha256sum >/dev/null; then
        sha256sum "$1" | awk '{print $1}'
    else
        shasum -a 256 "$1" | awk '{print $1}'
    fi
}

validate_database() {
    [[ -n "$DATABASE_PATH" ]] || fail "--database is required"
    DATABASE_PATH="$(cd -- "$(dirname -- "$DATABASE_PATH")" && pwd -P)/$(basename -- "$DATABASE_PATH")"
    [[ "$DATABASE_PATH" == *.lbdb ]] || fail "database must be a canonical .lbdb directory"
    validate_identifier "database artifact name" "$(basename -- "$DATABASE_PATH")"
    [[ -d "$DATABASE_PATH" && ! -L "$DATABASE_PATH" ]] \
        || fail "database must be a real directory"
    local item
    for item in database.lbug _mvp_v2_manifest.json; do
        [[ -f "$DATABASE_PATH/$item" && ! -L "$DATABASE_PATH/$item" \
            && -s "$DATABASE_PATH/$item" ]] \
            || fail "database artifact is missing a safe $item"
    done
}

validate_environment_file() {
    local mode
    [[ -f "$LOCAL_ENV_FILE" && ! -L "$LOCAL_ENV_FILE" && -s "$LOCAL_ENV_FILE" ]] \
        || fail "local env must be a non-empty regular non-symlink file"
    if mode="$(stat -c '%a' "$LOCAL_ENV_FILE" 2>/dev/null)"; then
        :
    else
        mode="$(stat -f '%Lp' "$LOCAL_ENV_FILE")"
    fi
    [[ "$mode" == "600" ]] || fail "local env must have mode 0600"
    if grep -Eq '^MVP_V2_SELORA_API_KEY_FILE=.+' "$LOCAL_ENV_FILE"; then
        fail "MVP_V2_SELORA_API_KEY_FILE is unsupported in temporary env mode"
    fi
    local name
    for name in MVP_V2_SELORA_URL MVP_V2_SELORA_MODEL MVP_V2_SELORA_API_KEY; do
        grep -Eq "^${name}=.+" "$LOCAL_ENV_FILE" \
            || fail "$name is required in local env"
    done
}

validate_secret_file() {
    local path="$1" label="$2" mode
    [[ -f "$path" && ! -L "$path" && -s "$path" ]] \
        || fail "$label must be a non-empty regular non-symlink file"
    if mode="$(stat -c '%a' "$path" 2>/dev/null)"; then
        :
    else
        mode="$(stat -f '%Lp' "$path")"
    fi
    [[ "$mode" == "600" ]] || fail "$label must have mode 0600"
}

ssh_target() {
    printf '%s@%s' "$DEPLOY_USER" "$DEPLOY_HOST"
}

ssh_script() {
    local target="$1" argument command="bash -s --"
    shift
    for argument in "$@"; do
        [[ "$argument" =~ ^[A-Za-z0-9._/:=-]+$ ]] \
            || fail "unsafe remote shell argument"
        command+=" $argument"
    done
    ssh "$target" "$command"
}

bootstrap_remote() {
    local target
    target="$(ssh_target)"
    ssh_script "$target" "$REMOTE_ROOT" <<'REMOTE'
set -Eeuo pipefail
root="$1"
[[ "$(uname -s)" == Linux ]] || { echo "remote host must run Linux" >&2; exit 20; }
grep -qi '^ID=ubuntu' /etc/os-release \
    || { echo "remote host must run Ubuntu" >&2; exit 21; }
for tool in install podman podman-compose rsync sha256sum curl flock python3; do
    command -v "$tool" >/dev/null \
        || { echo "remote tool is missing: $tool" >&2; exit 22; }
done
for path in "$root" "$root/releases" "$root/databases" "$root/secrets" \
    "$root/secrets/versions" "$root/state" "$root/backups" "$root/config" \
    "$root/logs" "$root/logs/gateway"; do
    [[ ! -L "$path" ]] || { echo "unsafe remote symlink: $path" >&2; exit 23; }
done
install -d -m 700 -- "$root" "$root/releases" "$root/databases" \
    "$root/secrets" "$root/secrets/versions" "$root/state" "$root/backups" \
    "$root/config" "$root/logs" "$root/logs/gateway"
REMOTE
}

transfer_environment() {
    local target temporary
    target="$(ssh_target)"
    temporary="$REMOTE_ENV_FILE.new.$RELEASE_ID"
    rsync --archive "$LOCAL_ENV_FILE" "$target:$temporary"
    ssh_script "$target" "$temporary" "$REMOTE_ENV_FILE" \
        "$REMOTE_ROOT/logs/gateway" <<'REMOTE'
set -Eeuo pipefail
temporary="$1"
env_file="$2"
gateway_log_path="$3"
trap 'rm -f -- "$temporary"' EXIT
python3 - "$temporary" "$gateway_log_path" <<'PY'
import os
import sys
from pathlib import Path

path = Path(sys.argv[1])
value = sys.argv[2]
key = "MVP_V2_GATEWAY_LOG_HOST_PATH"
lines = [line for line in path.read_text(encoding="utf-8").splitlines()
         if not line.startswith(f"{key}=")]
lines.append(f"{key}={value}")
temporary = path.with_name(f"{path.name}.normalized")
temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
os.chmod(temporary, 0o600)
os.replace(temporary, path)
PY
[[ -f "$temporary" && ! -L "$temporary" && -s "$temporary" ]] \
    || { echo "uploaded production env is missing or unsafe" >&2; exit 24; }
chmod 600 -- "$temporary"
[[ "$(stat -c '%a' "$temporary")" == 600 ]] \
    || { echo "uploaded production env must have mode 0600" >&2; exit 24; }
if grep -Eq '^MVP_V2_SELORA_API_KEY_FILE=.+' "$temporary"; then
    echo "Selora API key file setting is unsupported in direct env mode" >&2
    exit 26
fi
for name in MVP_V2_SELORA_URL MVP_V2_SELORA_MODEL MVP_V2_SELORA_API_KEY; do
    grep -Eq "^${name}=.+" "$temporary" \
        || { echo "$name is required in production env" >&2; exit 26; }
done
trap - EXIT
REMOTE
}

remote_host_preflight() {
    local target
    target="$(ssh_target)"
    ssh_script "$target" <<'REMOTE'
set -Eeuo pipefail
[[ "$(uname -s)" == Linux ]] || { echo "remote host must run Linux" >&2; exit 20; }
grep -qi '^ID=ubuntu' /etc/os-release \
    || { echo "remote host must run Ubuntu" >&2; exit 21; }
for tool in install podman podman-compose rsync sha256sum curl flock python3; do
    command -v "$tool" >/dev/null \
        || { echo "remote tool is missing: $tool" >&2; exit 22; }
done
podman info >/dev/null
podman-compose --version >/dev/null
printf 'remote host preflight passed; deploy will create or refresh its layout\n'
REMOTE
}

remote_preflight() {
    local target env_file
    target="$(ssh_target)"
    env_file="${1:-$REMOTE_ENV_FILE}"
    ssh_script "$target" "$REMOTE_ROOT" "$env_file" <<'REMOTE'
set -Eeuo pipefail
root="$1"
env_file="$2"
[[ "$(uname -s)" == Linux ]] || { echo "remote host must run Linux" >&2; exit 20; }
grep -qi '^ID=ubuntu' /etc/os-release \
    || { echo "remote host must run Ubuntu" >&2; exit 21; }
for tool in podman podman-compose rsync sha256sum curl flock python3; do
    command -v "$tool" >/dev/null \
        || { echo "remote tool is missing: $tool" >&2; exit 22; }
done
[[ -d "$root" && ! -L "$root" ]] \
    || { echo "remote root must be prepared as a real directory" >&2; exit 23; }
[[ -f "$env_file" && ! -L "$env_file" ]] \
    || { echo "server-side production env file is missing or unsafe" >&2; exit 24; }
[[ "$(stat -c '%a' "$env_file")" == 600 ]] \
    || { echo "server-side production env file must have mode 0600" >&2; exit 24; }
if grep -Eq '^MVP_V2_SELORA_API_KEY_FILE=.+' "$env_file"; then
    echo "Selora API key file setting is unsupported in direct env mode" >&2
    exit 26
fi
for name in MVP_V2_SELORA_URL MVP_V2_SELORA_MODEL MVP_V2_SELORA_API_KEY; do
    grep -Eq "^${name}=.+" "$env_file" \
        || { echo "$name is required in production env" >&2; exit 26; }
done
available_kb="$(df -Pk "$root" | awk 'NR==2 {print $4}')"
(( available_kb >= 1048576 )) \
    || { echo "remote root needs at least 1 GiB free" >&2; exit 25; }
podman info >/dev/null
podman-compose --version >/dev/null
printf 'remote preflight passed\n'
REMOTE
}

print_transfer_contract() {
    printf 'release allowlist:\n'
    sed -n 's/^+ \/\?/  /p' "$RELEASE_FILTER"
    printf '%s\n' \
        'excluded: .env* secrets/ .venv/ runtime/ logs/ caches/ debug artifacts'
    printf 'database artifact: %s\n' "$(basename -- "$DATABASE_PATH")"
}

dry_run_transfers() (
    local preview db_name
    preview="$(mktemp -d)"
    trap 'rm -rf -- "$preview"' EXIT
    db_name="$(basename -- "$DATABASE_PATH")"
    mkdir -p -- "$preview/release" "$preview/database/$db_name"
    rsync --archive --delete --itemize-changes --dry-run \
        --filter="merge $RELEASE_FILTER" "$PROJECT_ROOT/" "$preview/release/"
    rsync --archive --delete --itemize-changes --dry-run \
        "$DATABASE_PATH/" "$preview/database/$db_name/"
)

rsync_release() {
    local dry_flag="$1" target
    target="$(ssh_target)"
    local -a args=(--archive --delete --itemize-changes \
        --filter="merge $RELEASE_FILTER")
    [[ "$dry_flag" == true ]] && args+=(--dry-run)
    rsync "${args[@]}" "$PROJECT_ROOT/" \
        "$target:$REMOTE_ROOT/releases/$RELEASE_ID.tmp/"
}

rsync_database() {
    local dry_flag="$1" target db_name
    target="$(ssh_target)"
    db_name="$(basename -- "$DATABASE_PATH")"
    local -a args=(--archive --delete --itemize-changes)
    [[ "$dry_flag" == true ]] && args+=(--dry-run)
    rsync "${args[@]}" "$DATABASE_PATH/" \
        "$target:$REMOTE_ROOT/databases/$RELEASE_ID.tmp/$db_name/"
}

prepare_remote_upload() {
    local target
    target="$(ssh_target)"
    ssh_script "$target" "$REMOTE_ROOT" "$RELEASE_ID" <<'REMOTE'
set -Eeuo pipefail
root="$1"
release_id="$2"
umask 077
for path in "$root" "$root/releases" "$root/databases" "$root/secrets" \
    "$root/secrets/versions" "$root/state" "$root/backups" "$root/logs" \
    "$root/logs/gateway"; do
    [[ -d "$path" && ! -L "$path" ]] \
        || { echo "unsafe or missing remote directory: $path" >&2; exit 30; }
done
[[ ! -e "$root/releases/$release_id" && ! -L "$root/releases/$release_id" ]] \
    || { echo "release id already exists; choose a new --release-id" >&2; exit 31; }
[[ ! -e "$root/databases/$release_id" && ! -L "$root/databases/$release_id" ]] \
    || { echo "database release id already exists; choose a new --release-id" >&2; exit 31; }
[[ ! -e "$root/secrets/versions/$release_id" \
    && ! -L "$root/secrets/versions/$release_id" ]] \
    || { echo "secret release id already exists; choose a new --release-id" >&2; exit 31; }
rm -rf -- "$root/releases/$release_id.tmp" "$root/databases/$release_id.tmp" \
    "$root/secrets/versions/$release_id.tmp"
mkdir -m 700 -- "$root/releases/$release_id.tmp" \
    "$root/databases/$release_id.tmp" "$root/secrets/versions/$release_id.tmp"
REMOTE
}

transfer_secrets() {
    local target gateway telegram
    target="$(ssh_target)"
    gateway="$LOCAL_SECRETS_DIR/gateway_token"
    telegram="$LOCAL_SECRETS_DIR/telegram_bot_token"
    validate_secret_file "$gateway" "gateway secret"
    validate_secret_file "$telegram" "Telegram secret"
    rsync --archive "$gateway" \
        "$target:$REMOTE_ROOT/secrets/versions/$RELEASE_ID.tmp/gateway_token"
    rsync --archive "$telegram" \
        "$target:$REMOTE_ROOT/secrets/versions/$RELEASE_ID.tmp/telegram_bot_token"
}

activate_remote() {
    local target db_name database_hash manifest_hash
    target="$(ssh_target)"
    db_name="$(basename -- "$DATABASE_PATH")"
    database_hash="$(sha256_file "$DATABASE_PATH/database.lbug")"
    manifest_hash="$(sha256_file "$DATABASE_PATH/_mvp_v2_manifest.json")"
    ssh_script "$target" "$REMOTE_ROOT" "$RELEASE_ID" "$db_name" \
        "$database_hash" "$manifest_hash" "$REMOTE_ENV_FILE" "$HEALTH_PORT" \
        "$HEALTH_ATTEMPTS" < "$REMOTE_ACTIVATE_SCRIPT"
}

rollback_remote() {
    local target
    target="$(ssh_target)"
    ssh_script "$target" "$REMOTE_ROOT" "$REMOTE_ENV_FILE" \
        "$HEALTH_PORT" "$HEALTH_ATTEMPTS" < "$REMOTE_ROLLBACK_SCRIPT"
}

prune_remote() {
    local target
    target="$(ssh_target)"
    ssh_script "$target" "$REMOTE_ROOT" "$KEEP_RELEASES" <<'REMOTE'
set -Eeuo pipefail
root="$1"; keep="$2"
exec 9>"$root/state/deploy.lock"; flock -n 9 || exit 60
active_release="$(readlink -f "$root/current")"
active_database="$(readlink -f "$root/current-database")"
active_secrets="$(readlink -f "$root/current-secrets")"
previous_release="$(cat "$root/state/previous-release" 2>/dev/null || true)"
previous_database="$(cat "$root/state/previous-database" 2>/dev/null || true)"
previous_secrets="$(cat "$root/state/previous-secrets" 2>/dev/null || true)"
previous_env="$(cat "$root/state/previous-env" 2>/dev/null || true)"
prune_dir() {
    local directory="$1" active="$2" previous="$3" index
    mapfile -t artifacts < <(find "$directory" -mindepth 1 -maxdepth 1 -type d \
        ! -name '*.tmp' -printf '%T@ %p\n' | sort -rn | cut -d' ' -f2-)
    for (( index=keep; index<${#artifacts[@]}; index++ )); do
        [[ "${artifacts[$index]}" == "$active" \
            || "${artifacts[$index]}" == "$previous" ]] \
            || rm -rf -- "${artifacts[$index]}"
    done
}
prune_dir "$root/releases" "$active_release" "$previous_release"
prune_dir "$root/databases" "$active_database" "$previous_database"
prune_dir "$root/secrets/versions" "$active_secrets" "$previous_secrets"
mapfile -t env_backups < <(find "$root/backups" -mindepth 1 -maxdepth 1 -type f \
    -name 'production-env-*' -printf '%T@ %p\n' | sort -rn | cut -d' ' -f2-)
for (( index=keep; index<${#env_backups[@]}; index++ )); do
    [[ "${env_backups[$index]}" == "$previous_env" ]] \
        || rm -f -- "${env_backups[$index]}"
done
REMOTE
}


main() {
    parse_args "$@"
    validate_common
    case "$COMMAND" in
        preflight)
            remote_host_preflight
            ;;
        dry-run)
            validate_database
            validate_environment_file
            remote_host_preflight
            print_transfer_contract
            dry_run_transfers
            printf 'dry-run complete; no remote mutation was requested\n'
            ;;
        deploy)
            validate_database
            validate_environment_file
            bootstrap_remote
            transfer_environment
            remote_preflight "$REMOTE_ENV_FILE.new.$RELEASE_ID"
            prepare_remote_upload
            rsync_release false
            rsync_database false
            transfer_secrets
            activate_remote
            ;;
        rollback)
            remote_preflight
            rollback_remote
            ;;
        prune)
            remote_preflight
            prune_remote
            ;;
    esac
}

main "$@"
