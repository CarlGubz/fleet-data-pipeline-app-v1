"""Corrections Library — Phase 2 of AI_STRATEGY.md's Pillar B ("the Learning Loop",
§4). This is what makes column-mapping accuracy COMPOUND with volume instead of
staying flat: every confirmed mapping is captured once, here, and made available to
every later run — the current shape's own history AND its nearest fingerprint
neighbors' (core/fingerprint.py) — instead of dying with the run that produced it.

One append-only JSONL file, deliberately flat and inspectable (§4.3: "not a black-box
embedding blob") — a vector database only becomes worth the cost once similarity search
over embeddings is actually needed (AI_STRATEGY.md §3), which this project isn't at yet.

Every entry point here is meant to be wrapped by the caller in a broad try/except — same
convention as core/fingerprint.py: a read/write failure against the library file (e.g. a
read-only deployment filesystem) must never fail the run that's only trying to learn
from it.
"""
from __future__ import annotations
import json
from datetime import datetime, timezone

from .settings import ROOT

LIBRARY_PATH = ROOT / "config" / "corrections" / "library.jsonl"

# §4.1's three capture triggers, in decreasing trust order (lower number = more
# trusted). Only human review is ever eligible to feed Path 1's mechanical alias
# promotion (see tools/promote_aliases.py + §4.5 "machine-confirmed and human-confirmed
# records are never merged into one trust tier").
_TRUST_TIER = {"human_corrected": 0, "llm_confirmed": 1, "auto_accept": 2}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_record(
    *,
    fingerprint_id: str,
    customer_id: str,
    target: str,
    source_column: str,
    canonical_field: str,
    sample_values: list,
    resolution: str,
    confidence_at_capture: float,
    run_id: str,
    reviewer: str | None = None,
    original_proposal: dict | None = None,
) -> dict:
    """Build one corrections record — the exact shape in AI_STRATEGY.md §4.3, plus
    `customer_id` (not in the doc's example but needed for Path 1's per-customer alias
    promotion) and the optional human-review fields from §4.2's feedback contract.
    """
    record = {
        "fingerprint_id": fingerprint_id,
        "customer_id": customer_id,
        "target": target,
        "source_column": source_column,
        "canonical_field": canonical_field,
        "sample_values": list(sample_values or [])[:8],
        "resolution": resolution,
        "confidence_at_capture": round(float(confidence_at_capture), 3),
        "captured_at": _now(),
        "run_id": run_id,
    }
    if reviewer is not None:
        record["reviewer"] = reviewer
    if original_proposal is not None:
        record["original_proposal"] = original_proposal
    return record


def capture(record: dict) -> None:
    """Append one record to the library. Append-only, never edited in place (§4.3) —
    a bad correction is traced to the exact run/reviewer that introduced it and rolled
    back by superseding it with a newer record, never by rewriting history.
    """
    LIBRARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(LIBRARY_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, sort_keys=True) + "\n")


def load() -> list[dict]:
    """All captured records, oldest first. Empty list if nothing's been captured yet
    (no library file) — never an error, this is the normal state for a fresh deployment.
    """
    if not LIBRARY_PATH.exists():
        return []
    records = []
    with open(LIBRARY_PATH, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                records.append(json.loads(line))
    return records


def query(
    *,
    target: str | None = None,
    customer_id: str | None = None,
    fingerprint_ids: set | None = None,
    resolutions: set | None = None,
) -> list[dict]:
    """Records matching every given filter (None/omitted = no filter on that field)."""
    records = load()
    if target is not None:
        records = [r for r in records if r.get("target") == target]
    if customer_id is not None:
        records = [r for r in records if r.get("customer_id") == customer_id]
    if fingerprint_ids is not None:
        records = [r for r in records if r.get("fingerprint_id") in fingerprint_ids]
    if resolutions is not None:
        records = [r for r in records if r.get("resolution") in resolutions]
    return records


def top_k_examples(
    *,
    shape_id: str,
    neighbor_scores: dict,
    target: str,
    k: int = 5,
    min_neighbor_score: float = 0.3,
) -> list[dict]:
    """Best few-shot examples for `target`, drawn from this shape's OWN history and its
    nearest fingerprint neighbors (AI_STRATEGY.md §4.4 Path 2: "not just the current
    shape's own history... this is what generalizes across customers").

    `neighbor_scores` is fingerprint.match()'s `scores` dict (shape_id -> Jaccard
    similarity, as already computed once per run and carried in
    mapping_report["fingerprint"]["all_scores"]) — no new similarity computation here.
    A neighbor below `min_neighbor_score` is dropped: a weak lexical match is noise, not
    a useful worked example (mirrors AI_STRATEGY.md §6's false-positive-match risk).

    Ranked by (trust tier, neighbor similarity, recency) — human-confirmed beats
    LLM-confirmed beats deterministic auto_accept regardless of similarity, and within a
    tier a closer/more-recent match wins. De-duplicated by (source_column,
    canonical_field): the highest-ranked record for a given pair wins, so a repeatedly
    corrected header doesn't crowd out other useful examples with near-copies of itself.
    Conflicting records (the SAME source_column resolving to DIFFERENT canonical_fields)
    are a real signal, not an error — both survive dedup since they key differently
    (AI_STRATEGY.md §4.5), each still just one worked example among several presented to
    the LLM to weigh, never a forced answer.
    """
    eligible_shapes = {shape_id: 1.0}
    for other_shape, score in neighbor_scores.items():
        if other_shape != shape_id and score >= min_neighbor_score:
            eligible_shapes[other_shape] = score

    candidates = query(target=target, fingerprint_ids=set(eligible_shapes))

    # Two stable passes so the final order is (tier asc, similarity desc, recency
    # desc): sort by recency first (a plain string sort works — ISO 8601 timestamps
    # compare lexicographically the same as chronologically), then let the second,
    # coarser sort's stability preserve that ordering within each (tier, similarity) tie.
    candidates.sort(key=lambda rec: rec.get("captured_at", ""), reverse=True)
    candidates.sort(
        key=lambda rec: (
            _TRUST_TIER.get(rec.get("resolution"), 99),
            -eligible_shapes.get(rec.get("fingerprint_id"), 0.0),
        )
    )

    best_by_key: dict[tuple, dict] = {}
    order: list[tuple] = []
    for rec in candidates:
        key = (rec.get("source_column"), rec.get("canonical_field"))
        if key not in best_by_key:
            best_by_key[key] = rec
            order.append(key)

    return [best_by_key[key] for key in order[:k]]
