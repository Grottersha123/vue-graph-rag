from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT_ROOT / "scripts" / "deploy_ubuntu.sh"
FILTER = PROJECT_ROOT / "scripts" / "deploy" / "rsync-release.filter"
COMPATIBLE_COMPOSE = """services:
  backend:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /var/lib/mvp-v2/gateway-logs
  telegram:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /var/lib/mvp-v2/gateway-logs
"""
MISMATCHED_LOG_BIND_COMPOSE = """services:
  backend:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /tmp/not-gateway-logs
      - type: bind
        source: /tmp/static-logs
        target: /var/lib/mvp-v2/gateway-logs
  telegram:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /var/lib/mvp-v2/gateway-logs
"""
DECOY_SERVICE_COMPOSE = """x-decoy:
  backend:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /var/lib/mvp-v2/gateway-logs
services:
  backend:
    volumes:
      - type: bind
        source: /tmp/static-logs
        target: /var/lib/mvp-v2/gateway-logs
  telegram:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /var/lib/mvp-v2/gateway-logs
"""
DUPLICATE_VOLUMES_COMPOSE = """services:
  backend:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /var/lib/mvp-v2/gateway-logs
    volumes:
      - type: bind
        source: /tmp/static-logs
        target: /var/lib/mvp-v2/gateway-logs
  telegram:
    volumes:
      - type: bind
        source: "${MVP_V2_GATEWAY_LOG_HOST_PATH:-./runtime/logs/gateway}"
        target: /var/lib/mvp-v2/gateway-logs
"""


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


@pytest.fixture
def deploy_fixture(tmp_path: Path) -> dict[str, object]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    journal = tmp_path / "commands.log"
    payloads = tmp_path / "ssh-payloads.log"
    _write_executable(
        fake_bin / "ssh",
        """#!/usr/bin/env bash
set -eu
payload="$(cat)"
printf 'ssh' >> "$FAKE_COMMAND_JOURNAL"
printf ' %q' "$@" >> "$FAKE_COMMAND_JOURNAL"
printf '\\n' >> "$FAKE_COMMAND_JOURNAL"
printf '%s\\n---\\n' "$payload" >> "$FAKE_SSH_PAYLOADS"
if [[ "${FAKE_FAIL_ACTIVATE:-0}" == 1 \
    && "$payload" == *"database checksum mismatch"* ]]; then
    echo "database checksum mismatch" >&2
    exit 43
fi
echo "remote preflight passed"
""",
    )
    _write_executable(
        fake_bin / "rsync",
        """#!/usr/bin/env bash
set -eu
printf 'rsync' >> "$FAKE_COMMAND_JOURNAL"
printf ' %q' "$@" >> "$FAKE_COMMAND_JOURNAL"
printf '\\n' >> "$FAKE_COMMAND_JOURNAL"
echo '>f+++++++++ allowlisted-artifact'
""",
    )
    database = tmp_path / "support.lbdb"
    database.mkdir()
    (database / "database.lbug").write_bytes(b"ready database")
    (database / "_mvp_v2_manifest.json").write_text(
        '{"database_name":"support"}', encoding="utf-8"
    )
    secrets = tmp_path / "secrets"
    secrets.mkdir(mode=0o700)
    gateway_value = "GATEWAY_SENTINEL_VALUE"
    telegram_value = "TELEGRAM_SENTINEL_VALUE"
    for name, value in {
        "gateway_token": gateway_value,
        "telegram_bot_token": telegram_value,
    }.items():
        path = secrets / name
        path.write_text(value, encoding="utf-8")
        path.chmod(0o600)
    local_env = tmp_path / ".env"
    selora_value = "SELORA_ENV_SENTINEL_VALUE"
    local_env.write_text(
        "MVP_V2_SELORA_URL=https://api.selora.lol\n"
        "MVP_V2_SELORA_MODEL=deepseek-v4.1-flash-1017\n"
        f"MVP_V2_SELORA_API_KEY={selora_value}\n",
        encoding="utf-8",
    )
    local_env.chmod(0o600)
    environment = os.environ.copy()
    environment.update(
        {
            "PATH": f"{fake_bin}:{environment['PATH']}",
            "FAKE_COMMAND_JOURNAL": str(journal),
            "FAKE_SSH_PAYLOADS": str(payloads),
            "MVP_V2_LOCAL_SECRETS_DIR": str(secrets),
            "MVP_V2_LOCAL_ENV_FILE": str(local_env),
        }
    )
    return {
        "database": database,
        "environment": environment,
        "journal": journal,
        "payloads": payloads,
        "sentinels": (gateway_value, telegram_value, selora_value),
        "local_env": local_env,
    }


def _run(
    fixture: dict[str, object], command: str, *extra: str
) -> subprocess.CompletedProcess[str]:
    database = fixture["database"]
    assert isinstance(database, Path)
    environment = fixture["environment"]
    assert isinstance(environment, dict)
    return subprocess.run(
        [
            "bash",
            str(SCRIPT),
            command,
            "--host",
            "zeroai-a9",
            "--user",
            "zeroai",
            "--remote-root",
            "/opt/mvp-v2",
            "--release-id",
            "release-1",
            "--database",
            str(database),
            *extra,
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )


def test_help_and_shell_syntax_have_no_network_side_effects(tmp_path: Path) -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT), "--help"],
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    syntax = subprocess.run(
        ["bash", "-n", str(SCRIPT)],
        cwd=PROJECT_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0
    assert "dry-run" in result.stdout
    assert syntax.returncode == 0, syntax.stderr
    assert not (tmp_path / "commands.log").exists()


def test_release_filter_is_an_allowlist_and_excludes_sensitive_paths() -> None:
    rules = FILTER.read_text(encoding="utf-8").splitlines()

    assert "+ /src/***" in rules
    assert "+ /Containerfile" in rules
    assert "+ /docker-compose.yml" in rules
    assert "+ /docker-compose.local.yml" not in rules
    assert rules[-1] == "- /***"
    assert not any(
        forbidden in line
        for line in rules
        for forbidden in (".env", "secrets", ".venv", "runtime", "logs")
    )


def test_dry_run_uses_only_read_only_preflight_and_rsync_dry_run(
    deploy_fixture: dict[str, object],
) -> None:
    result = _run(deploy_fixture, "dry-run")

    assert result.returncode == 0, result.stderr
    assert "dry-run complete; no remote mutation was requested" in result.stdout
    assert ".env* secrets/ .venv/ runtime/ logs/ caches/" in result.stdout
    journal_path = deploy_fixture["journal"]
    payload_path = deploy_fixture["payloads"]
    assert isinstance(journal_path, Path)
    assert isinstance(payload_path, Path)
    journal = journal_path.read_text(encoding="utf-8")
    payload = payload_path.read_text(encoding="utf-8")
    assert sum(line.startswith("rsync ") for line in journal.splitlines()) == 2
    assert journal.count("--dry-run") == 2
    assert "mkdir" not in payload
    assert "mv " not in payload
    assert "chmod" not in payload
    assert "podman-compose up" not in payload


def test_unsafe_remote_paths_fail_before_ssh(
    deploy_fixture: dict[str, object],
) -> None:
    environment = deploy_fixture["environment"]
    assert isinstance(environment, dict)
    for remote_root in ("/", "/home/zeroai/prod/mvp-v2;touch-pwned"):
        result = subprocess.run(
            [
                "bash",
                str(SCRIPT),
                "preflight",
                "--host",
                "zeroai-a9",
                "--user",
                "zeroai",
                "--remote-root",
                remote_root,
            ],
            cwd=PROJECT_ROOT,
            env=environment,
            text=True,
            capture_output=True,
            check=False,
        )
        assert result.returncode != 0
        assert "remote root" in result.stderr

    database = deploy_fixture["database"]
    assert isinstance(database, Path)
    unsafe_database = database.with_name("support;touch-pwned.lbdb")
    unsafe_database.mkdir()
    for name in ("database.lbug", "_mvp_v2_manifest.json"):
        (unsafe_database / name).write_text("sentinel", encoding="utf-8")
    result = subprocess.run(
        [
            "bash",
            str(SCRIPT),
            "dry-run",
            "--host",
            "zeroai-a9",
            "--user",
            "zeroai",
            "--database",
            str(unsafe_database),
        ],
        cwd=PROJECT_ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode != 0
    assert "database artifact name is unsafe" in result.stderr
    journal_path = deploy_fixture["journal"]
    assert isinstance(journal_path, Path)
    assert not journal_path.exists()


def test_deploy_keeps_secret_values_out_of_output_and_command_journal(
    deploy_fixture: dict[str, object],
) -> None:
    result = _run(deploy_fixture, "deploy")

    assert result.returncode == 0, result.stderr
    journal_path = deploy_fixture["journal"]
    payload_path = deploy_fixture["payloads"]
    assert isinstance(journal_path, Path)
    assert isinstance(payload_path, Path)
    observed = result.stdout + result.stderr
    observed += journal_path.read_text(encoding="utf-8")
    observed += payload_path.read_text(encoding="utf-8")
    sentinels = deploy_fixture["sentinels"]
    assert isinstance(sentinels, tuple)
    assert all(value not in observed for value in sentinels)
    assert "--env-file" in observed
    assert "podman-compose -p mvp_v2" in observed
    journal = journal_path.read_text(encoding="utf-8")
    local_env = deploy_fixture["local_env"]
    assert isinstance(local_env, Path)
    assert str(local_env) in journal
    assert "/opt/mvp-v2/config/production.env.new.release-1" in journal
    payload = payload_path.read_text(encoding="utf-8")
    assert "install -d -m 700" in payload
    assert 'mv -f -- "$temporary" "$env_file"' in payload


def test_checksum_failure_stops_deployment_without_exposing_secrets(
    deploy_fixture: dict[str, object],
) -> None:
    environment = deploy_fixture["environment"]
    assert isinstance(environment, dict)
    environment["FAKE_FAIL_ACTIVATE"] = "1"

    result = _run(deploy_fixture, "deploy")

    assert result.returncode == 43
    assert "database checksum mismatch" in result.stderr
    sentinels = deploy_fixture["sentinels"]
    assert isinstance(sentinels, tuple)
    assert all(value not in result.stdout + result.stderr for value in sentinels)


def test_activation_contract_has_lock_health_rollback_and_no_unsafe_ssh_flags() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    source += (PROJECT_ROOT / "scripts/deploy/remote_activate.sh").read_text(
        encoding="utf-8"
    )
    source += (PROJECT_ROOT / "scripts/deploy/remote_rollback.sh").read_text(
        encoding="utf-8"
    )

    assert "flock -n" in source
    assert "compose ps" in source
    assert "if ! wait_ready" in source
    assert "rollback" in source
    assert "mv -Tf" in source
    assert "podman-compose -p mvp_v2 --env-file" in source
    assert "systemctl" not in source
    assert "StrictHostKeyChecking=no" not in source
    assert "set -x" not in source
    assert "--chmod" not in source
    compose = (PROJECT_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "MVP_V2_OLLAMA_BASE_URL" in compose
    assert "MVP_V2_OLLAMA_ALLOWED_LAN_HOSTS" in compose
    assert "127.0.0.1:${MVP_V2_API_PORT:-8010}:8000" in compose
    assert 'HEALTH_PORT="${MVP_V2_HEALTH_PORT:-8010}"' in source
    assert "MVP_V2_SELORA_API_KEY:" in compose
    assert "depends_on:" not in compose
    assert not (PROJECT_ROOT / "docker-compose.local.yml").exists()
    assert "compose up --build --force-recreate -d >/dev/null 2>&1" in source
    makefile = (PROJECT_ROOT / "Makefile").read_text(encoding="utf-8")
    assert "up --build --force-recreate -d >/dev/null 2>&1" in makefile
    assert "previous-env" in source


def test_artificial_failure_after_activation_restores_previous_pointers(
    tmp_path: Path,
) -> None:
    root = tmp_path / "remote"
    for name in (
        "releases",
        "databases",
        "secrets/versions",
        "state",
        "backups",
        "config",
    ):
        (root / name).mkdir(parents=True, exist_ok=True)
    previous_release = root / "releases" / "previous"
    previous_release.mkdir()
    (previous_release / "docker-compose.yml").write_text(
        COMPATIBLE_COMPOSE, encoding="utf-8"
    )
    previous_database = root / "databases" / "previous"
    previous_database.mkdir()
    previous_secrets = root / "secrets" / "versions" / "previous"
    previous_secrets.mkdir()
    for name in ("gateway_token", "telegram_bot_token"):
        secret = previous_secrets / name
        secret.write_text("previous-sentinel", encoding="utf-8")
        secret.chmod(0o600)
    (root / "current").symlink_to(previous_release)
    (root / "current-database").symlink_to(previous_database)
    (root / "current-secrets").symlink_to(previous_secrets)

    release_tmp = root / "releases" / "release-1.tmp"
    (release_tmp / "src").mkdir(parents=True)
    (release_tmp / "docker-compose.yml").write_text(
        COMPATIBLE_COMPOSE, encoding="utf-8"
    )
    database_tmp = root / "databases" / "release-1.tmp" / "support.lbdb"
    database_tmp.mkdir(parents=True)
    database_file = database_tmp / "database.lbug"
    manifest_file = database_tmp / "_mvp_v2_manifest.json"
    database_file.write_bytes(b"ready database")
    manifest_file.write_text('{"database_name":"support"}', encoding="utf-8")
    secret_tmp = root / "secrets" / "versions" / "release-1.tmp"
    secret_tmp.mkdir()
    for name in ("gateway_token", "telegram_bot_token"):
        secret = secret_tmp / name
        secret.write_text("sentinel", encoding="utf-8")
        secret.chmod(0o600)
    env_file = root / "config" / "production.env"
    old_env = "MVP_V2_DATABASE_NAME=support-old\n"
    env_file.write_text(old_env, encoding="utf-8")
    env_file.chmod(0o600)
    staged_env = env_file.with_name("production.env.new.release-1")
    staged_env.write_text("MVP_V2_DATABASE_NAME=support-new\n", encoding="utf-8")
    staged_env.chmod(0o600)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    compose_count = tmp_path / "compose-count"
    curl_count = tmp_path / "curl-count"
    _write_executable(
        fake_bin / "podman-compose",
        """#!/usr/bin/env bash
set -eu
if [[ " $* " == *" config "* ]]; then
    printf 'non-json config output\n'
    exit 97
fi
count=0
[[ -f "$FAKE_COMPOSE_COUNT" ]] && count="$(cat "$FAKE_COMPOSE_COUNT")"
count=$((count + 1))
printf '%s' "$count" > "$FAKE_COMPOSE_COUNT"
exit 0
""",
    )
    _write_executable(
        fake_bin / "curl",
        """#!/usr/bin/env bash
set -eu
count=0
[[ -f "$FAKE_CURL_COUNT" ]] && count="$(cat "$FAKE_CURL_COUNT")"
count=$((count + 1))
printf '%s' "$count" > "$FAKE_CURL_COUNT"
if (( count >= 2 )); then
    printf '{"status":"ready"}\n'
    exit 0
fi
exit 1
""",
    )
    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    environment["FAKE_COMPOSE_COUNT"] = str(compose_count)
    environment["FAKE_CURL_COUNT"] = str(curl_count)

    result = subprocess.run(
        [
            "bash",
            str(PROJECT_ROOT / "scripts/deploy/remote_activate.sh"),
            str(root),
            "release-1",
            "support.lbdb",
            _sha256(database_file),
            _sha256(manifest_file),
            str(env_file),
            "8000",
            "1",
        ],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 49
    assert (root / "current").resolve() == previous_release
    assert (root / "current-database").resolve() == previous_database
    assert compose_count.read_text(encoding="utf-8") == "4"
    assert curl_count.read_text(encoding="utf-8") == "2"
    assert (root / "current-secrets").resolve() == previous_secrets
    assert env_file.read_text(encoding="utf-8") == old_env
    previous_env = Path(
        (root / "state" / "previous-env").read_text(encoding="utf-8").strip()
    )
    assert previous_env.is_file()
    assert stat.S_IMODE(previous_env.stat().st_mode) == 0o600
    override = json.loads(
        (root / "state" / "gateway-log-compose.json").read_text(encoding="utf-8")
    )
    assert "environment" not in override["services"]["backend"]
    assert "secrets" not in override["services"]["backend"]
    assert "volumes" not in override["services"]["backend"]
    assert "environment" not in override["services"]["telegram"]
    assert "secrets" not in override["services"]["telegram"]
    assert "volumes" not in override["services"]["telegram"]

    failed_release = root / "releases" / "release-1"
    failed_database = root / "databases" / "release-1"
    failed_secrets = root / "secrets" / "versions" / "release-1"
    (root / "state" / "previous-release").write_text(str(failed_release) + "\n")
    (root / "state" / "previous-database").write_text(str(failed_database) + "\n")
    (root / "state" / "previous-secrets").write_text(str(failed_secrets) + "\n")
    previous_env.write_text("MVP_V2_DATABASE_NAME=rollback-target\n", encoding="utf-8")
    previous_env.chmod(0o600)
    current_before_manual = "MVP_V2_DATABASE_NAME=current-before-manual\n"
    env_file.write_text(current_before_manual, encoding="utf-8")
    env_file.chmod(0o600)
    compose_count.unlink()
    curl_count.unlink()
    manual = subprocess.run(
        [
            "bash",
            str(PROJECT_ROOT / "scripts/deploy/remote_rollback.sh"),
            str(root),
            str(env_file),
            "8000",
            "1",
        ],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert manual.returncode == 52
    assert (root / "current").resolve() == previous_release
    assert (root / "current-database").resolve() == previous_database
    assert (root / "current-secrets").resolve() == previous_secrets
    assert env_file.read_text(encoding="utf-8") == current_before_manual
    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600
    assert curl_count.read_text(encoding="utf-8") == "2"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("compose_content", "expected_returncode"),
    [
        (COMPATIBLE_COMPOSE, 58),
        (MISMATCHED_LOG_BIND_COMPOSE, 45),
        (DECOY_SERVICE_COMPOSE, 45),
        (DUPLICATE_VOLUMES_COMPOSE, 45),
    ],
)
def test_failed_first_activation_removes_unready_pointers_and_env(
    tmp_path: Path,
    compose_content: str,
    expected_returncode: int,
) -> None:
    root = tmp_path / "remote"
    for name in (
        "releases",
        "databases",
        "secrets/versions",
        "state",
        "backups",
        "config",
    ):
        (root / name).mkdir(parents=True, exist_ok=True)
    release_tmp = root / "releases" / "release-1.tmp"
    (release_tmp / "src").mkdir(parents=True)
    (release_tmp / "docker-compose.yml").write_text(compose_content, encoding="utf-8")
    database_tmp = root / "databases" / "release-1.tmp" / "support.lbdb"
    database_tmp.mkdir(parents=True)
    database_file = database_tmp / "database.lbug"
    manifest_file = database_tmp / "_mvp_v2_manifest.json"
    database_file.write_bytes(b"ready database")
    manifest_file.write_text('{"database_name":"support"}', encoding="utf-8")
    secrets_tmp = root / "secrets" / "versions" / "release-1.tmp"
    secrets_tmp.mkdir()
    for name in ("gateway_token", "telegram_bot_token"):
        secret = secrets_tmp / name
        secret.write_text("sentinel", encoding="utf-8")
        secret.chmod(0o600)
    env_file = root / "config" / "production.env"
    staged_env = env_file.with_name("production.env.new.release-1")
    staged_env.write_text("MVP_V2_DATABASE_NAME=support\n", encoding="utf-8")
    staged_env.chmod(0o600)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    _write_executable(
        fake_bin / "podman-compose",
        """#!/usr/bin/env bash
set -eu
if [[ " $* " == *" config "* ]]; then
    printf 'non-json config output\n'
    exit 97
fi
exit 1
""",
    )
    environment = os.environ.copy()
    environment["PATH"] = f"{fake_bin}:{environment['PATH']}"
    result = subprocess.run(
        [
            "bash",
            str(PROJECT_ROOT / "scripts/deploy/remote_activate.sh"),
            str(root),
            "release-1",
            "support.lbdb",
            _sha256(database_file),
            _sha256(manifest_file),
            str(env_file),
            "8010",
            "1",
        ],
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == expected_returncode
    assert not (root / "current").exists()
    assert not (root / "current-database").exists()
    assert not (root / "current-secrets").exists()
    assert not env_file.exists()
