#!/usr/bin/env bash
set -Eeuo pipefail
root="$1"; release_id="$2"; db_name="$3"; expected_db="$4"
expected_manifest="$5"; env_file="$6"; health_port="$7"; attempts="$8"
release_tmp="$root/releases/$release_id.tmp"
database_tmp="$root/databases/$release_id.tmp"
secrets_tmp="$root/secrets/versions/$release_id.tmp"
env_tmp="$env_file.new.$release_id"
release="$root/releases/$release_id"
database="$root/databases/$release_id"
secrets="$root/secrets/versions/$release_id"
env_backup="$root/backups/production-env-$release_id.previous"
lock="$root/state/deploy.lock"
override="$root/state/gateway-log-compose.json"

exec 9>"$lock"
flock -n 9 || { echo "another deployment is active" >&2; exit 40; }
[[ -d "$release_tmp" && ! -L "$release_tmp" ]] || exit 41
[[ -d "$database_tmp/$db_name" && ! -L "$database_tmp/$db_name" ]] || exit 42
[[ -d "$secrets_tmp" && ! -L "$secrets_tmp" ]] || exit 42
[[ -f "$env_tmp" && ! -L "$env_tmp" && -s "$env_tmp"     && "$(stat -c '%a' "$env_tmp")" == 600 ]]     || { echo "unsafe or missing staged production env" >&2; exit 42; }
actual_db="$(sha256sum "$database_tmp/$db_name/database.lbug" | awk '{print $1}')"
actual_manifest="$(sha256sum "$database_tmp/$db_name/_mvp_v2_manifest.json" | awk '{print $1}')"
[[ "$actual_db" == "$expected_db" && "$actual_manifest" == "$expected_manifest" ]]     || { echo "database checksum mismatch" >&2; exit 43; }
manifest_name="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8"))["database_name"])'     "$database_tmp/$db_name/_mvp_v2_manifest.json")"
[[ "$db_name" == "$manifest_name.lbdb" ]]     || { echo "database manifest name does not match artifact" >&2; exit 44; }
[[ -f "$release_tmp/docker-compose.yml" && -d "$release_tmp/src" ]] || exit 45
validate_log_bind_contract() {
    local compose_file="$1"
    python3 - "$compose_file" <<'PY'
import re
import sys
from pathlib import Path

compose_lines = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
expected_source = "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
expected_target = "/var/lib/mvp-v2/gateway-logs"


def fail() -> None:
    raise SystemExit(1)


def is_content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def indentation(line: str) -> int:
    prefix = line[: len(line) - len(line.lstrip(" "))]
    if "\t" in prefix or line[len(prefix) :].startswith("\t"):
        fail()
    return len(prefix)


def key_pattern(indent: int, key: str) -> re.Pattern[str]:
    quoted_key = rf'(?:{re.escape(key)}|"{re.escape(key)}"|\'{re.escape(key)}\')'
    return re.compile(rf"^ {{{indent}}}{quoted_key}[ \t]*:")


def unique_mapping_start(
    start: int,
    end: int,
    indent: int,
    key: str,
) -> int:
    pattern = key_pattern(indent, key)
    matches = [
        index
        for index in range(start, end)
        if is_content(compose_lines[index]) and pattern.match(compose_lines[index])
    ]
    if len(matches) != 1:
        fail()
    index = matches[0]
    if not re.fullmatch(
        rf" {{{indent}}}{re.escape(key)}:[ \t]*(?:#.*)?",
        compose_lines[index],
    ):
        fail()
    return index


def block_end(start: int, limit: int, indent: int) -> int:
    for index in range(start + 1, limit):
        line = compose_lines[index]
        if is_content(line) and indentation(line) <= indent:
            return index
    return limit


def scalar(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value.split(" #", maxsplit=1)[0].strip()


def service_volume_entries(services_start: int, services_end: int, service: str) -> list[dict[str, str]]:
    service_start = unique_mapping_start(
        services_start + 1,
        services_end,
        2,
        service,
    )
    service_end = block_end(service_start, services_end, 2)
    volumes_start = unique_mapping_start(
        service_start + 1,
        service_end,
        4,
        "volumes",
    )
    volumes_end = block_end(volumes_start, service_end, 4)

    entries: list[dict[str, str]] = []
    current: dict[str, str] | None = None
    for line in compose_lines[volumes_start + 1 : volumes_end]:
        if not is_content(line):
            continue
        item = re.fullmatch(r"      -[ \t]+([^:]+):[ \t]*(.*)", line)
        field = re.fullmatch(r"        ([^:]+):[ \t]*(.*)", line)
        if item:
            if current is not None:
                entries.append(current)
            current = {item.group(1).strip(): scalar(item.group(2))}
        elif field and current is not None:
            key = field.group(1).strip()
            if key in current:
                fail()
            current[key] = scalar(field.group(2))
        else:
            fail()
    if current is not None:
        entries.append(current)
    return entries


services_start = unique_mapping_start(0, len(compose_lines), 0, "services")
services_end = block_end(services_start, len(compose_lines), 0)
for service_name in ("backend", "telegram"):
    target_mounts = [
        entry
        for entry in service_volume_entries(
            services_start,
            services_end,
            service_name,
        )
        if entry.get("target") == expected_target
    ]
    if (
        len(target_mounts) != 1
        or target_mounts[0].get("type") != "bind"
        or target_mounts[0].get("source") != expected_source
    ):
        fail()

PY
}
validate_log_bind_contract "$release_tmp/docker-compose.yml" \
    || { echo "release lacks the parameterized gateway log bind contract" >&2; exit 45; }
for path in "$release" "$database" "$secrets" "$env_backup"; do
    [[ ! -e "$path" && ! -L "$path" ]]         || { echo "release id already exists" >&2; exit 45; }
done
for name in gateway_token telegram_bot_token; do
    secret="$secrets_tmp/$name"
    [[ -f "$secret" && ! -L "$secret" && -s "$secret"         && "$(stat -c '%a' "$secret")" == 600 ]]         || { echo "unsafe or missing staged secret: $name" >&2; exit 46; }
done

previous_release="$(if [[ -L "$root/current" ]]; then readlink -f "$root/current"; fi)"
previous_database="$(if [[ -L "$root/current-database" ]]; then readlink -f "$root/current-database"; fi)"
previous_secrets="$(if [[ -L "$root/current-secrets" ]]; then readlink -f "$root/current-secrets"; fi)"
if [[ -n "$previous_release" ]]; then
    [[ -f "$previous_release/docker-compose.yml" ]] \
        && validate_log_bind_contract "$previous_release/docker-compose.yml" \
        || { echo "previous release lacks the gateway log bind contract" >&2; exit 45; }
fi

previous_env=""
if [[ -e "$env_file" || -L "$env_file" ]]; then
    [[ -f "$env_file" && ! -L "$env_file"         && "$(stat -c '%a' "$env_file")" == 600 ]]         || { echo "active production env is unsafe" >&2; exit 46; }
    cp --preserve=mode -- "$env_file" "$env_backup"
    chmod 600 "$env_backup"
    previous_env="$env_backup"
fi

override_tmp="$override.tmp"
rm -f -- "$override_tmp"
python3 - "$override_tmp" <<'PY'
import json
import sys
from pathlib import Path

output_path = sys.argv[1]
common = {"userns_mode": "keep-id:uid=10001,gid=10001"}
payload = {"services": {"backend": common, "telegram": common}}
Path(output_path).write_text(json.dumps(payload), encoding="utf-8")
PY
chmod 600 "$override_tmp"
mv -Tf -- "$override_tmp" "$override"

printf '%s\n' "$previous_release" > "$root/state/previous-release"
printf '%s\n' "$previous_database" > "$root/state/previous-database"
printf '%s\n' "$previous_secrets" > "$root/state/previous-secrets"
printf '%s\n' "$previous_env" > "$root/state/previous-env"

mv -- "$release_tmp" "$release"
chmod -R a-w "$database_tmp"
mv -- "$database_tmp" "$database"
chmod 700 "$secrets_tmp"
chmod 600 "$secrets_tmp/gateway_token" "$secrets_tmp/telegram_bot_token"
mv -- "$secrets_tmp" "$secrets"
mv -f -- "$env_tmp" "$env_file"
chmod 600 "$env_file"

set_pointer() {
    local target="$1" pointer="$2" temporary
    temporary="$pointer.new"
    rm -f -- "$temporary"
    ln -s -- "$target" "$temporary"
    mv -Tf -- "$temporary" "$pointer"
}
set_pointer "$release" "$root/current"
set_pointer "$database" "$root/current-database"
set_pointer "$secrets" "$root/current-secrets"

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

restore_env() {
    local source="$1" temporary="$env_file.restore"
    if [[ -n "$source" ]]; then
        [[ -f "$source" && ! -L "$source"             && "$(stat -c '%a' "$source")" == 600 ]] || return 1
        cp --preserve=mode -- "$source" "$temporary"
        chmod 600 "$temporary"
        mv -f -- "$temporary" "$env_file"
    else
        rm -f -- "$env_file"
    fi
}

restore_previous() {
    echo "health failed; restoring previous release, database, secrets, and env" >&2
    restore_env "$previous_env" || return 1
    if [[ -z "$previous_release" || ! -d "$previous_release" ||         -z "$previous_database" || ! -d "$previous_database" ||         -z "$previous_secrets" || ! -d "$previous_secrets" ]]; then
        rm -f -- "$root/current" "$root/current-database" "$root/current-secrets"
        echo "previous deployment targets are unavailable" >&2
        return 1
    fi
    set_pointer "$previous_release" "$root/current"
    set_pointer "$previous_database" "$root/current-database"
    set_pointer "$previous_secrets" "$root/current-secrets"
    compose up --build --force-recreate -d >/dev/null 2>&1 || return 1
    if wait_ready; then
        compose ps
        echo "previous deployment restored and ready" >&2
        return 0
    fi
    compose ps || true
    echo "previous deployment failed recovery health check" >&2
    return 1
}

if ! compose up --build --force-recreate -d >/dev/null 2>&1; then
    restore_previous || exit 58
    exit 48
fi
if ! wait_ready; then
    compose ps || true
    restore_previous || exit 59
    exit 49
fi
compose ps
printf 'release %s is ready
' "$release_id"
