"""Lexical shape fingerprinting — Phase 1 of AI_STRATEGY.md's Pillar A.

A content-based signal, computed and logged on every run ALONGSIDE the existing
filename-based prompt-variant detection (core/settings.detect_prompt_variant) — it does
NOT yet select a config/prompt (see AI_STRATEGY.md §5 Phase 1: "logged but not yet
decision-making... gathers real data on how well content-based matching would have
performed, with zero behavior change"). Phase 2 promotes this to the primary signal and
adds embedding-based similarity once the library is large enough to need it.

A fingerprint is just the order-invariant, lowercased set of column headers actually
resolved into role_to_sheet for this run (the same header evidence core/profiling.py
already extracts — no new parsing). It's compared against a small on-disk library — one
entry per customer/shape seen so far — by header-set Jaccard similarity: cheap,
explainable, no new infrastructure (AI_STRATEGY.md §3: "a vector database only becomes
worth the operational cost once similarity search over embeddings is actually needed").

Every entry point here is meant to be wrapped by the caller in a broad try/except this
is only ever logging ALONGSIDE — a read/write failure against the library file (e.g. a
read-only deployment filesystem) must never fail the run itself.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone

import pandas as pd

from .settings import ROOT

LIBRARY_PATH = ROOT / "config" / "fingerprints" / "library.json"


def _normalize_headers(df: pd.DataFrame) -> list[str]:
    return sorted({str(c).strip().lower() for c in df.columns if str(c).strip()})


def compute(frames: dict, role_to_sheet: dict) -> dict:
    """Fingerprint of the sheets actually resolved for this run (role_to_sheet's
    values), not every sheet in the source workbook — an unrelated tab would just add
    noise to the header set this is meant to identify the shape by.
    """
    roles = {role: _normalize_headers(frames[sheet]) for role, sheet in role_to_sheet.items()}
    header_set = sorted({h for headers in roles.values() for h in headers})
    return {"roles": roles, "header_set": header_set}


def load_library() -> dict:
    if not LIBRARY_PATH.exists():
        return {}
    with open(LIBRARY_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def save_library(library: dict) -> None:
    LIBRARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LIBRARY_PATH, "w", encoding="utf-8") as fh:
        json.dump(library, fh, indent=2, sort_keys=True)


def _jaccard(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def match(fingerprint: dict, library: dict) -> dict:
    """Best-matching library entry by header-set Jaccard similarity, plus every
    candidate's score — a small library, so scoring all of them is cheap and keeps this
    fully auditable in mapping_report (AI_STRATEGY.md §6: "always surfacing the match +
    its score... never silently").
    """
    scores = {
        shape_id: round(_jaccard(fingerprint["header_set"], entry["header_set"]), 3)
        for shape_id, entry in library.items()
    }
    best_id = max(scores, key=scores.get) if scores else None
    return {
        "best_id": best_id,
        "best_score": scores.get(best_id, 0.0) if best_id else 0.0,
        "scores": scores,
    }


def record(library: dict, shape_id: str, fingerprint: dict) -> None:
    """Seed or grow this shape's library entry in place. An existing entry's header set
    is UNIONED with this run's, never replaced — a legitimately variable shape (e.g. an
    optional column present on some of a customer's exports but not others) still
    accumulates into one library entry instead of fragmenting per minor variation.
    """
    now = datetime.now(timezone.utc).isoformat()
    entry = library.get(shape_id)
    if entry is None:
        library[shape_id] = {
            "roles": fingerprint["roles"],
            "header_set": fingerprint["header_set"],
            "run_count": 1,
            "first_seen": now,
            "last_seen": now,
        }
        return
    for role, headers in fingerprint["roles"].items():
        entry["roles"][role] = sorted(set(entry["roles"].get(role, [])) | set(headers))
    entry["header_set"] = sorted(set(entry["header_set"]) | set(fingerprint["header_set"]))
    entry["run_count"] = entry.get("run_count", 0) + 1
    entry["last_seen"] = now


def compute_and_record(frames: dict, role_to_sheet: dict, shape_id: str) -> dict:
    """Compute this run's fingerprint, match it against the library BEFORE recording
    (so `self_score` reflects prior runs of this same shape, not this one leaking into
    its own comparison), then grow the library entry. Returns the report-ready summary
    for mapping_report["fingerprint"].
    """
    fp = compute(frames, role_to_sheet)
    library = load_library()
    result = match(fp, library)
    record(library, shape_id, fp)
    save_library(library)
    return {
        "shape_id": shape_id,
        "best_match": result["best_id"],
        "best_score": result["best_score"],
        "self_score": result["scores"].get(shape_id),
        "all_scores": result["scores"],
    }
