"""Pipeline orchestration — deliberately simple: three sequential steps, plain function calls.

    normalize  ->  enrich (per dataset)  ->  validate (per dataset)

    1. normalize  normalizer-mapper agent: customer workbook/CSVs -> partial NEO and/or LAO CSVs
    2. enrich     Azure Function (AMT Snowflake join) — placeholder client until connected
    3. validate   enrichment-validator agent: rule engine (+ optional AI) -> verdict per row

No framework, no message bus: the agents are in-process Python callables (see
agent_registry.py) and each step's result is persisted to the run's ``run.json`` so the UI
can poll progress. The first failing step fails the run; later steps are marked skipped.

Run folder layout (everything one run produces lives under data/runs/<run_id>/):

    uploads/                                  files as uploaded
    PartialFiles/<run>-<Customer>-NEO-partial.csv ...   normalizer output (+ audit companions)
    NEO_enriched.csv                          enrichment output (sibling of PartialFiles)
    NEO-final.csv, NEO-exceptions.csv         validator output (same folder, by the agent's own rule)
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from . import agent_registry
from .config import settings
from .models import InputMode, RunFile, RunState, Step
from .services.enrichment import EnrichmentError, get_enrichment_client
from .store import RUN_FILE, store

log = logging.getLogger("pipeline")

GMT8 = timezone(timedelta(hours=8))  # same wall-clock convention as the normalizer's run ids
EXCEL_EXT = {".xlsx", ".xls", ".xlsm", ".xlsb"}
DATASETS = ("NEO", "LAO")


class PipelineError(RuntimeError):
    pass


@dataclass
class RunRequest:
    customer_id: str = "default"
    customer_name: Optional[str] = None
    input_mode: InputMode = "auto"
    input_files: list[Path] = field(default_factory=list)
    reference_files: dict[str, Path] = field(default_factory=dict)  # dataset -> CSV for validator BR-26..28
    use_ai: bool = True
    batch_size: int = 20
    enrichment_mode: str = "mock"


# --------------------------------------------------------------------------- helpers


def new_run_id() -> str:
    return f"{datetime.now(GMT8).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_filename(name: str) -> str:
    name = Path(name or "upload").name
    return re.sub(r"[^\w.\- ()]", "_", name).strip() or "upload"


def initial_state(run_id: str, req: RunRequest) -> RunState:
    return RunState(
        run_id=run_id,
        customer_id=req.customer_id,
        customer_name=req.customer_name,
        input_mode=req.input_mode,
        input_files=[p.name for p in req.input_files],
        reference_files={ds: p.name for ds, p in req.reference_files.items()},
        use_ai=req.use_ai,
        enrichment_mode=req.enrichment_mode,  # type: ignore[arg-type]
        created_at=_now(),
        steps=[
            Step(name="normalize", label="Normalize & map (normalizer-mapper agent)"),
            Step(name="enrich", label="Enrich from AMT Snowflake (Azure Function)"),
            Step(name="validate", label="Validate enrichment (enrichment-validator agent)"),
        ],
    )


def _jsonable(value: Any) -> Any:
    """Agent reports can hold numpy/pandas scalars; round-trip through json with a str fallback."""
    return json.loads(json.dumps(value, default=str))


def _rel(run_dir: Path, location: Any) -> Any:
    """Local path -> run-relative posix path; blob paths ('container/blob') pass through."""
    if not isinstance(location, str):
        return location
    try:
        return Path(location).resolve().relative_to(run_dir.resolve()).as_posix()
    except (ValueError, OSError):
        return location


@contextmanager
def _step(run_id: str, name: str) -> Iterator[dict]:
    """Marks a step running, yields a dict the body fills with its detail, then marks the
    outcome. Exceptions are recorded on the step and re-raised to abort the pipeline."""
    detail: dict[str, Any] = {}

    def _start(st: RunState) -> None:
        step = next(s for s in st.steps if s.name == name)
        step.status, step.started_at = "running", _now()

    store.update(run_id, _start)
    try:
        yield detail
    except Exception as exc:
        def _fail(st: RunState) -> None:
            step = next(s for s in st.steps if s.name == name)
            step.status, step.finished_at = "failed", _now()
            step.detail, step.error = _jsonable(detail), f"{type(exc).__name__}: {exc}"
        store.update(run_id, _fail)
        raise
    else:
        def _ok(st: RunState) -> None:
            step = next(s for s in st.steps if s.name == name)
            step.status, step.finished_at, step.detail = "succeeded", _now(), _jsonable(detail)
        store.update(run_id, _ok)


def _resolve_mode(req: RunRequest) -> str:
    if req.input_mode != "auto":
        return req.input_mode
    if len(req.input_files) == 1:
        return "single"
    return "workbooks" if all(p.suffix.lower() in EXCEL_EXT for p in req.input_files) else "reference_files"


# --------------------------------------------------------------------------- steps


def _normalize(run_id: str, run_dir: Path, req: RunRequest, detail: dict) -> dict[str, Path]:
    mode = _resolve_mode(req)
    refs = [{"path": str(p)} for p in req.input_files]
    request: dict[str, Any] = {
        "run_id": run_id,
        "customer_id": req.customer_id,
        # The agent writes <output_dir>/<run_id>/PartialFiles/...; output_dir = runs dir keeps
        # that folder identical to this run's folder.
        "output_dir": str(settings.runs_dir),
    }
    if req.customer_name:
        request["customer_name"] = req.customer_name
    if mode == "single":
        request["input"] = refs[0]
    else:
        request[mode] = refs

    result = agent_registry.run_normalizer(request)
    detail["input_mode"] = mode
    if result.get("status") != "succeeded":
        raise PipelineError(result.get("error") or "normalizer-mapper agent failed")

    detail["customer_name"] = result.get("customer_name")
    detail["mapping_report"] = result.get("mapping_report")
    detail["outputs"] = {k: _rel(run_dir, v) for k, v in result.get("outputs", {}).items()}

    partials = {ds: Path(result["outputs"][ds]) for ds in DATASETS if ds in result.get("outputs", {})}
    if not partials:
        raise PipelineError(
            "The normalizer produced no NEO or LAO output — check the mapping_report for warnings."
        )
    store.update(run_id, lambda st: setattr(st, "datasets", list(partials)))
    return partials


def _enrich(run_id: str, run_dir: Path, req: RunRequest, partials: dict[str, Path], detail: dict) -> dict[str, Any]:
    client = get_enrichment_client(req.enrichment_mode)
    results = {}
    for ds, partial in partials.items():
        res = client.enrich(run_id=run_id, dataset_type=ds, partial_csv=partial, run_dir=run_dir)
        results[ds] = res
        detail[ds] = {
            "mode": res.mode,
            "placeholder": res.placeholder,
            "handoff": res.handoff,
            "enriched_file": _rel(run_dir, str(res.enriched_path)) if res.enriched_path else None,
            "notes": res.notes,
        }
    return results


def _validate(run_id: str, run_dir: Path, req: RunRequest, enrichment: dict[str, Any], detail: dict) -> None:
    failures = []
    for ds, enriched in enrichment.items():
        request: dict[str, Any] = {
            "dataset_type": ds,
            "run_id": run_id,
            "use_ai": req.use_ai,
            "batch_size": req.batch_size,
        }
        if enriched.enriched_path:
            request["input"] = {"path": str(enriched.enriched_path)}
        else:
            # Enriched file lives in Blob Storage: pass the function's hand-off payload verbatim,
            # the validator derives input/dataset_type from Container + EnrichedFile itself.
            request.update(enriched.handoff)
        if ds in req.reference_files:
            request["reference"] = {"path": str(req.reference_files[ds])}

        result = agent_registry.run_validator(request)
        if result.get("status") != "succeeded":
            detail[ds] = {"status": "failed", "error": result.get("error")}
            failures.append(f"{ds}: {result.get('error')}")
            continue
        detail[ds] = {
            "status": "succeeded",
            "summary": result.get("summary"),
            "validated_file": _rel(run_dir, result.get("output_csv_path")),
            "exceptions_file": _rel(run_dir, result.get("exception_csv_path")),
            "reference_used": ds in req.reference_files,
        }
    if failures:
        raise PipelineError("; ".join(failures))


# --------------------------------------------------------------------------- entrypoint


def execute_run(run_id: str, req: RunRequest) -> None:
    """Runs the whole pipeline for an already-created run. Never raises; outcome is in run.json."""
    run_dir = store.run_dir(run_id)
    store.update(run_id, lambda st: setattr(st, "status", "running"))
    try:
        with _step(run_id, "normalize") as d:
            partials = _normalize(run_id, run_dir, req, d)
        with _step(run_id, "enrich") as d:
            enrichment = _enrich(run_id, run_dir, req, partials, d)
        with _step(run_id, "validate") as d:
            _validate(run_id, run_dir, req, enrichment, d)
        outcome, error = "succeeded", None
    except (PipelineError, EnrichmentError) as exc:
        outcome, error = "failed", str(exc)
    except Exception as exc:  # unexpected — keep the traceback in the server log
        log.exception("run %s crashed", run_id)
        outcome, error = "failed", f"{type(exc).__name__}: {exc}"

    def _finish(st: RunState) -> None:
        st.status, st.error, st.finished_at = outcome, error, _now()  # type: ignore[assignment]
        for step in st.steps:
            if step.status == "pending":
                step.status = "skipped"

    store.update(run_id, _finish)


def list_run_files(run_id: str) -> list[RunFile]:
    run_dir = store.run_dir(run_id)
    files = []
    for p in sorted(run_dir.rglob("*")):
        rel = p.relative_to(run_dir).as_posix()
        if not p.is_file() or p.name == RUN_FILE or rel.startswith("uploads/") or p.suffix != ".csv":
            continue
        name = p.name
        dataset = next((ds for ds in DATASETS if ds in name.upper()), None)
        if "PartialFiles" in rel:
            category = "partial"
        elif name.endswith("_enriched.csv"):
            category = "enriched"
        elif name.endswith("-final.csv"):
            category = "validated"
        elif name.endswith("-exceptions.csv"):
            category = "exceptions"
        else:
            category = "other"
        files.append(RunFile(path=rel, size=p.stat().st_size, category=category, dataset=dataset))
    return files
