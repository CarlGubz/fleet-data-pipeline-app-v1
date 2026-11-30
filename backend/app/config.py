"""Application settings. Everything is an environment variable (see ../.env.example).

IMPORTANT: this module loads backend/.env into os.environ *before* anything imports the
vendored agents — both agents read their configuration (USE_LLM, MODEL_PROVIDER,
STORAGE_BACKEND, PROJECT_ENDPOINT, ...) from the process environment at import time.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_DIR / ".env", override=False)

AGENTS_DIR = BACKEND_DIR / "agents"


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AppSettings:
    # Where every run's inputs/outputs live: <DATA_DIR>/runs/<run_id>/...
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", str(BACKEND_DIR / "data"))).resolve())
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if o.strip()
        )
    )
    frontend_dist: Path = field(
        default_factory=lambda: Path(os.getenv("FRONTEND_DIST", str(BACKEND_DIR.parent / "frontend" / "dist"))).resolve()
    )
    max_concurrent_runs: int =field(default_factory=lambda: int(os.getenv("MAX_CONCURRENT_RUNS", "2")))

    # --- Snowflake enrichment (Azure Function) ---
    # "mock"            -> placeholder: passes the normalized CSV through unchanged (default)
    # "azure_function"  -> POST to ENRICHMENT_FUNCTION_URL (see app/services/enrichment.py)
    enrichment_mode: str = field(default_factory=lambda: os.getenv("ENRICHMENT_MODE", "mock").strip().lower())
    enrichment_function_url: str = field(default_factory=lambda: os.getenv("ENRICHMENT_FUNCTION_URL", "").strip())
    enrichment_function_key: str = field(default_factory=lambda: os.getenv("ENRICHMENT_FUNCTION_KEY", "").strip())
    enrichment_timeout_s: float = field(default_factory=lambda: float(os.getenv("ENRICHMENT_TIMEOUT_S", "300")))

    # Default for the validator's AI plausibility layer (still needs PROJECT_ENDPOINT +
    # MODEL_DEPLOYMENT_NAME to actually run; otherwise the validator silently stays deterministic).
    validator_use_ai_default: bool = field(default_factory=lambda: _bool("VALIDATOR_USE_AI", True))

    @property
    def runs_dir(self) -> Path:
        return self.data_dir / "runs"


settings = AppSettings()
settings.runs_dir.mkdir(parents=True, exist_ok=True)
