"""Settings for qatlas-match.

Mirrors the sibling microservices: the config file is the ONLY source
(no environment variables). Read paths, first existing wins:

1. ``~/.qatlas/match.yaml``          (bare-metal / local dev)
2. ``/etc/qatlas-match/config.yaml`` (container mount point)

Only the top-level ``match:`` section is read; unknown keys are ignored
and any load failure falls back to defaults — the service must never
crash-loop over a broken YAML file. NEVER share qatlasd's own
``~/.qatlas/config.yaml`` with this service (qatlasd rejects unknown
keys strictly); give it this dedicated file instead.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import yaml
from pydantic import BaseModel

DEFAULT_CONFIG_PATHS = (
    Path.home() / ".qatlas" / "match.yaml",
    Path("/etc/qatlas-match/config.yaml"),
)


class Settings(BaseModel):
    """The ``match:`` section schema."""

    # Shared secret with qatlasd (match.remote.token). Empty/None disables
    # inbound auth — acceptable ONLY on a trusted internal network.
    service_token: Optional[str] = None

    # Container listen port (qatlas-search is 8600, qatlas-rag 8801;
    # qatlas-match takes 8601).
    service_port: int = 8601

    # Read-only DSN of the central papers registry — the same database
    # qatlasd itself uses, e.g.
    # postgresql://qatlas:secret@postgres:5432/qatlas
    postgres_dsn: str = ""

    request_timeout: float = 15.0


def _coerce(value: Any) -> Any:
    if isinstance(value, str) and not value.strip():
        return None
    return value


def get_settings(paths: list[Path] | tuple[Path, ...] | None = None) -> Settings:
    """Load Settings from the first existing config path. Never raises."""
    if paths is None:
        paths = DEFAULT_CONFIG_PATHS
    for path in paths:
        try:
            if not path.is_file():
                continue
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 — degrade to defaults, never crash
            continue
        if not isinstance(raw, dict):
            continue
        section = raw.get("match")
        if section is None:
            section = raw  # tolerate a file that is just the match: body
        if not isinstance(section, dict):
            continue
        data: dict[str, Any] = {
            k: _coerce(v) for k, v in section.items() if k in Settings.model_fields
        }
        # Nested postgres.dsn form.
        pg = section.get("postgres")
        if isinstance(pg, dict) and isinstance(pg.get("dsn"), str):
            data.setdefault("postgres_dsn", pg["dsn"].strip())
        try:
            return Settings(**data)
        except Exception:  # noqa: BLE001
            continue
    return Settings()


def get_config_path(paths: list[Path] | tuple[Path, ...] | None = None) -> Path | None:
    """The config file the process would load (for CLI diagnostics)."""
    if paths is None:
        paths = DEFAULT_CONFIG_PATHS
    for path in paths:
        if path.is_file():
            return path
    return None
