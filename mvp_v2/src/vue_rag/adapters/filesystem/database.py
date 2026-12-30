from pathlib import Path

from vue_rag.application.dump_lifecycle.manifests import (
    DATABASE_FORMAT,
    DatabaseManifest,
)
from vue_rag.application.json_encoding import canonical_json_bytes
from vue_rag.domain.schema_registry import SCHEMA_PROFILE_SHA256


def read_database_manifest(artifact: Path) -> DatabaseManifest:
    if artifact.is_symlink() or not artifact.is_dir() or artifact.suffix != ".lbdb":
        raise ValueError("database artifact must be a real .lbdb directory")
    manifest_path = artifact / "_mvp_v2_manifest.json"
    database_path = artifact / "database.lbug"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ValueError("database manifest is missing")
    if database_path.is_symlink() or not database_path.is_file():
        raise ValueError("database file is missing")
    raw = manifest_path.read_bytes()
    manifest = DatabaseManifest.model_validate_json(raw)
    if manifest.format != DATABASE_FORMAT:
        raise ValueError("database format is unsupported")
    if manifest.schema_profile_sha256 != SCHEMA_PROFILE_SHA256:
        raise ValueError("database schema profile is incompatible")
    if canonical_json_bytes(manifest.canonical_payload()) != raw:
        raise ValueError("database manifest is not canonical")
    return manifest
