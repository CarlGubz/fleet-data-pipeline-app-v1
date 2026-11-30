"""Confidence Gate — Phase 1 of AI_STRATEGY.md's Pillar D.

Pure reporting: reads the `column_confidence_summary`/`mappings` that
mapping_engine.py's `_assemble_outputs` has already computed and decides whether to
flag the run as needing review. It never touches scoring or mapping logic itself — the
deterministic numbers from core/scorer.py and the LLM refinement in core/llm_mapper.py
stand exactly as they do today.

"High confidence regardless of format" (the business goal in AI_STRATEGY.md's opening)
cannot mean silently inflating the number or lowering the bar for a hard shape — that
would violate this project's own non-goals (README.md §9: "no invented columns/values").
It has to mean telling you clearly when the number falls short, and naming exactly which
columns/bands are dragging it down, instead of a bare number buried in a nested report.
"""
from __future__ import annotations

# 90% default, per-customer overridable via cfg["scoring"]["confidence_gate"] — some
# legitimately sparse shapes (e.g. a customer with no serial-number column at all) may
# never clear 90% and that's an honest fact about the data, not a bug (AI_STRATEGY.md
# §2 Pillar D).
_DEFAULT_THRESHOLD = 0.9


def compute(report: dict, cfg: dict) -> dict:
    """Adds `confidence_gate`, `needs_review`, and `review_reason` to `report` in place
    (mapping_engine.py's existing convention of building up `report` incrementally) and
    returns the gate summary dict.

    Gates on each target's `{target}_mean` (report["column_confidence_summary"]) —
    already scoped to the fields actually delivered in <target>.csv, not every
    customer_file field (see core/row_confidence.py / mapping_engine.py's own comments
    on `output_cols`/`deliverable_vals`). A target with no mean (not built this run, or
    no customer_file fields at all) is skipped — nothing to gate.
    """
    threshold = cfg.get("scoring", {}).get("confidence_gate", _DEFAULT_THRESHOLD)
    summary = report.get("column_confidence_summary", {})
    mappings = report.get("mappings", {})

    gate = {"threshold": threshold, "targets": {}}
    needs_review = False
    review_reasons = []

    for target, tcfg in cfg.get("targets", {}).items():
        mean = summary.get(f"{target}_mean")
        if mean is None:
            continue

        output_cols = set(tcfg.get("output_columns", []))
        low_fields = sorted(
            (
                {
                    "canonical_field": r["canonical_field"],
                    "source_column": r.get("source_column"),
                    "confidence": r["confidence"],
                    "band": r["band"],
                }
                for r in mappings.get(target, [])
                if r.get("source_class") == "customer_file"
                and r["canonical_field"] in output_cols
                and r.get("confidence") is not None
                and r["confidence"] < threshold
            ),
            key=lambda d: d["confidence"],
        )

        passed = mean >= threshold
        gate["targets"][target] = {
            "mean": mean,
            "passed": passed,
            "low_confidence_fields": low_fields,
        }
        if not passed:
            needs_review = True
            detail = ", ".join(
                f"{d['canonical_field']} ({d['confidence']:.2f}, {d['band']})"
                for d in low_fields
            ) or "no individual field detail available"
            review_reasons.append(
                f"{target}: mean confidence {mean:.2f} is below the {threshold:.2f} "
                f"threshold — dragged down by {detail}."
            )

    gate["needs_review"] = needs_review
    report["confidence_gate"] = gate
    report["needs_review"] = needs_review
    report["review_reason"] = review_reasons
    return gate
