#!/usr/bin/env bash
set -Eeuo pipefail
root="$1"; env_file="$2"; health_port="$3"; attempts="$4"
exec 9>"$root/state/deploy.lock"; flock -n 9 || exit 50
previous_release="$(cat "$root/state/previous-release")"
previous_database="$(cat "$root/state/previous-database")"
previous_secrets="$(cat "$root/state/previous-secrets")"
previous_env="$(cat "$root/state/previous-env")"
current_release="$(readlink -f "$root/current")"
current_database="$(readlink -f "$root/current-database")"
current_secrets="$(readlink -f "$root/current-secrets")"
for path in "$previous_release" "$previous_database" "$previous_secrets"     "$current_release" "$current_database" "$current_secrets"; do
    [[ -n "$path" && -d "$path" && ! -L "$path" ]]         || { echo "rollback targets are unavailable" >&2; exit 51; }
done
[[ -n "$previous_env" && -f "$previous_env" && ! -L "$previous_env"     && "$(stat -c '%a' "$previous_env")" == 600 ]]     || { echo "previous production env is unavailable" >&2; exit 51; }
[[ -f "$env_file" && ! -L "$env_file"     && "$(stat -c '%a' "$env_file")" == 600 ]]     || { echo "current production env is unavailable" >&2; exit 51; }
current_env="$root/backups/production-env-manual-$(date -u +%Y%m%dT%H%M%SZ).current"
[[ ! -e "$current_env" && ! -L "$current_env" ]] || exit 51
cp --preserve=mode -- "$env_file" "$current_env"
chmod 600 "$current_env"

set_pointer() {
    local target="$1" pointer="$2" temporary
    temporary="$pointer.rollback"
    rm -f -- "$temporary"
    ln -s -- "$target" "$temporary"
    mv -Tf -- "$temporary" "$pointer"
}
replace_env() {
    local source="$1" temporary="$env_file.rollback"
    cp --preserve=mode -- "$source" "$temporary"
    chmod 600 "$temporary"
    mv -f -- "$temporary" "$env_file"
}
override="$root/state/gateway-log-compose.json"
[[ -f "$override" && ! -L "$override" ]]     || { echo "Compose override is unavailable" >&2; exit 51; }
compose() {
    MVP_V2_DATABASES_DIRECTORY="$root/current-database"     MVP_V2_GATEWAY_LOG_HOST_PATH="$root/logs/gateway"     MVP_V2_BACKEND_TOKEN_FILE="$root/current-secrets/gateway_token"     TELEGRAM_BOT_TOKEN_FILE="$root/current-secrets/telegram_bot_token"     podman-compose -p mvp_v2 --env-file "$env_file"         -f "$root/current/docker-compose.yml" -f "$override" "$@"
}
wait_ready() {
    local attempt
    for (( attempt=1; attempt<=attempts; attempt++ )); do
        if curl --fail --silent --max-time 3             "http://127.0.0.1:$health_port/health"             | grep -q '"status":"ready"'; then
            return 0
        fi
        (( attempt < attempts )) && sleep 2
    done
    return 1
}
set_pointer "$previous_release" "$root/current"
set_pointer "$previous_database" "$root/current-database"
set_pointer "$previous_secrets" "$root/current-secrets"
replace_env "$previous_env"
if compose up --build --force-recreate -d >/dev/null 2>&1 && wait_ready; then
    printf '%s\n' "$current_release" > "$root/state/previous-release"
    printf '%s\n' "$current_database" > "$root/state/previous-database"
    printf '%s\n' "$current_secrets" > "$root/state/previous-secrets"
    printf '%s\n' "$current_env" > "$root/state/previous-env"
    compose ps
    exit 0
fi
echo "rollback target failed; restoring original deployment" >&2
set_pointer "$current_release" "$root/current"
set_pointer "$current_database" "$root/current-database"
set_pointer "$current_secrets" "$root/current-secrets"
replace_env "$current_env"
if compose up --build --force-recreate -d >/dev/null 2>&1 && wait_ready; then
    compose ps
    echo "original deployment restored and ready" >&2
    exit 52
fi
compose ps || true
echo "original deployment failed recovery health check" >&2
exit 53
