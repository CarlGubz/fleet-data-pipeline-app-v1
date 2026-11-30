"""Loads the two vendored agents side by side.

Both agents ship a top-level ``agent.py`` (different entrypoints, same module name), so
they can't both be ``import agent``. Each agent's folder is put on sys.path (so its own
``core.*`` / ``src.*`` imports keep working untouched — the vendored copies are verbatim)
and its ``agent.py`` is loaded under a unique module name.

Agents are loaded lazily, after app.config has loaded .env into the environment.
"""
from __future__ import annotations

import importlib.util
import sys
from functools import lru_cache
from types import ModuleType

from . import config  # noqa: F401  (side effect: loads .env before agents read os.environ)
from .config import AGENTS_DIR

NORMALIZER_DIR = AGENTS_DIR / "normalizer_mapper"
VALIDATOR_DIR = AGENTS_DIR / "enrichment_validator"


def _load(module_name: str, root) -> ModuleType:
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    spec = importlib.util.spec_from_file_location(module_name, root / "agent.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def normalizer_agent() -> ModuleType:
    """Exposes run_agent(request) -> dict"""
    return _load("normalizer_mapper_agent", NORMALIZER_DIR)


@lru_cache(maxsize=1)
def validator_agent() -> ModuleType:
    """Exposes run_validation_agent(request) -> dict"""
    return _load("enrichment_validator_agent", VALIDATOR_DIR)


def run_normalizer(request: dict) -> dict:
    return normalizer_agent().run_agent(request)


def run_validator(request: dict) -> dict:
    return validator_agent().run_validation_agent(request)


def customer_catalog() -> list[dict]:
    normalizer_agent()  # make sure core.* is importable
    from core.settings import CUSTOMER_DISPLAY_NAMES, list_customers

    ids = list_customers()
    return [{"id": cid, "name": CUSTOMER_DISPLAY_NAMES.get(cid, cid)} for cid in ids]


def agent_status() -> dict:
    """Which optional AI layers are actually usable with the current environment."""
    normalizer_agent()
    from core.settings import settings as n_settings

    validator_agent()
    from src.ai_reasoning import ai_configured

    return {
        "normalizer": {
            "llm_configured": n_settings.llm_configured(),
            "provider": n_settings.resolved_provider,
            "storage_backend": n_settings.STORAGE_BACKEND,
        },
        "validator": {"ai_configured": bool(ai_configured())},
    }
