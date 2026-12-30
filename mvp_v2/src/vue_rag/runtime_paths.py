from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator


class UiRuntimeConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    working_root: Path
    dumps_root: Path
    databases_root: Path
    ladybug_home: Path

    @field_validator("working_root", "dumps_root", "databases_root", "ladybug_home")
    @classmethod
    def confined(cls, value: Path) -> Path:
        runtime = (Path(__file__).resolve().parents[2] / "runtime").resolve()
        resolved = value.resolve()
        if not resolved.is_relative_to(runtime):
            raise ValueError("runtime paths must remain under mvp_v2/runtime")
        return resolved


def default_runtime_config() -> UiRuntimeConfig:
    runtime = Path(__file__).resolve().parents[2] / "runtime"
    return UiRuntimeConfig(
        working_root=Path(os.environ.get("MVP_V2_WORKING_ROOT", runtime / "mvp_data")),
        dumps_root=Path(os.environ.get("MVP_V2_DUMPS_ROOT", runtime / "dumps")),
        databases_root=Path(
            os.environ.get("MVP_V2_DATABASES_ROOT", runtime / "databases")
        ),
        ladybug_home=Path(
            os.environ.get("MVP_V2_LADYBUG_HOME", runtime / "ladybug-home")
        ),
    )
