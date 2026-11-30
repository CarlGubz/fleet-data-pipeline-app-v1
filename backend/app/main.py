"""FastAPI backend for the integrated fleet-data pipeline.

    POST /api/runs                       upload file(s) + options, start a pipeline run (async)
    GET  /api/runs                       list runs
    GET  /api/runs/{id}                  run state (poll this): steps, per-step detail, errors
    GET  /api/runs/{id}/files            output CSVs the run produced
    GET  /api/runs/{id}/files/{path}     download one
    GET  /api/runs/{id}/preview?path=    first N rows of one CSV, as JSON
    GET  /api/customers                  onboarded customer profiles
    GET  /api/health                     liveness + which AI layers / enrichment mode are active

Run:  uvicorn app.main:app --reload --port 8000    (from backend/)
"""
from __future__ import annotations

import csv
import shutil
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import agent_registry
from .config import settings
from .models import CustomerOut, EnrichmentMode, InputMode, RunFile, RunState
from .orchestrator import (
    DATASETS,
    RunRequest,
    execute_run,
    initial_state,
    list_run_files,
    new_run_id,
    safe_filename,
)
from .store import store

@asynccontextmanager
async def lifespan(app: FastAPI):
    store.fail_interrupted()
    # Agents are synchronous, CPU/IO-heavy Python: runs execute on a small thread pool so
    # POST /api/runs returns immediately and the UI polls GET /api/runs/{id}.
    app.state.executor = ThreadPoolExecutor(max_workers=settings.max_concurrent_runs, thread_name_prefix="pipeline")
    yield
    app.state.executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="Fleet Data Pipeline", version="1.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "enrichment": {
            "mode": settings.enrichment_mode,
            "function_configured": bool(settings.enrichment_function_url),
        },
        "agents": agent_registry.agent_status(),
    }


@app.get("/api/customers", response_model=list[CustomerOut])
def customers() -> list[dict]:
    return agent_registry.customer_catalog()


def _save_upload(upload: UploadFile, dest_dir: Path, taken: set[str]) -> Path:
    name = safe_filename(upload.filename or "upload")
    stem, suffix, n = Path(name).stem, Path(name).suffix, 1
    while name in taken:  # two uploads with the same name must not overwrite each other
        n += 1
        name = f"{stem}-{n}{suffix}"
    taken.add(name)
    dest = dest_dir / name
    with dest.open("wb") as fh:
        shutil.copyfileobj(upload.file, fh)
    return dest


@app.post("/api/runs", response_model=RunState, status_code=202)
def create_run(
    request: Request,
    files: list[UploadFile] = File(..., description="Customer workbook(s) or reference CSV(s)"),
    customer_id: str = Form("default"),
    customer_name: Optional[str] = Form(None),
    input_mode: InputMode = Form("auto"),
    use_ai: bool = Form(settings.validator_use_ai_default),
    batch_size: int = Form(20, ge=1, le=200),
    enrichment_mode: Optional[EnrichmentMode] = Form(None, description="Override ENRICHMENT_MODE for this run"),
    reference_neo: Optional[UploadFile] = File(None, description="AMT reference CSV for NEO validation (BR-26..28)"),
    reference_lao: Optional[UploadFile] = File(None, description="AMT reference CSV for LAO validation (BR-26..28)"),
) -> RunState:
    files = [f for f in files if f.filename]
    if not files:
        raise HTTPException(422, "At least one input file is required")
    if customer_id not in {c["id"] for c in agent_registry.customer_catalog()} | {"default"}:
        raise HTTPException(422, f"Unknown customer_id {customer_id!r}")

    run_id = new_run_id()
    upload_dir = store.run_dir(run_id) / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    taken: set[str] = set()
    req = RunRequest(
        customer_id=customer_id,
        customer_name=(customer_name or "").strip() or None,
        input_mode=input_mode,
        input_files=[_save_upload(f, upload_dir, taken) for f in files],
        use_ai=use_ai,
        batch_size=batch_size,
        enrichment_mode=enrichment_mode or settings.enrichment_mode,
    )
    for ds, up in (("NEO", reference_neo), ("LAO", reference_lao)):
        if up is not None and up.filename:
            req.reference_files[ds] = _save_upload(up, upload_dir, taken)

    state = initial_state(run_id, req)
    store.save(state)
    request.app.state.executor.submit(execute_run, run_id, req)
    return state


@app.get("/api/runs", response_model=list[RunState])
def list_runs() -> list[RunState]:
    return store.list()


def _get_run(run_id: str) -> RunState:
    state = store.get(run_id) if "/" not in run_id and ".." not in run_id else None
    if state is None:
        raise HTTPException(404, f"Run {run_id!r} not found")
    return state


@app.get("/api/runs/{run_id}", response_model=RunState)
def get_run(run_id: str) -> RunState:
    return _get_run(run_id)


@app.get("/api/runs/{run_id}/files", response_model=list[RunFile])
def run_files(run_id: str) -> list[RunFile]:
    _get_run(run_id)
    return list_run_files(run_id)


def _resolve_file(run_id: str, rel_path: str) -> Path:
    _get_run(run_id)
    run_dir = store.run_dir(run_id).resolve()
    target = (run_dir / rel_path).resolve()
    if run_dir not in target.parents or not target.is_file():  # blocks ../ traversal
        raise HTTPException(404, "File not found")
    return target


@app.get("/api/runs/{run_id}/files/{rel_path:path}")
def download_file(run_id: str, rel_path: str) -> FileResponse:
    target = _resolve_file(run_id, rel_path)
    return FileResponse(target, filename=target.name, media_type="text/csv")


@app.get("/api/runs/{run_id}/preview")
def preview_file(run_id: str, path: str, limit: int = Query(50, ge=1, le=500)) -> dict:
    target = _resolve_file(run_id, path)
    if target.suffix.lower() != ".csv":
        raise HTTPException(415, "Only CSV files can be previewed")
    rows, total = [], 0
    with target.open(newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        columns = reader.fieldnames or []
        for row in reader:
            total += 1
            if total <= limit:
                rows.append(row)
    return {"path": path, "columns": columns, "rows": rows, "total_rows": total, "truncated": total > limit}


@app.get("/api/datasets")
def datasets() -> list[str]:
    return list(DATASETS)


# Production: serve the built React app (frontend/dist, or FRONTEND_DIST) from the same origin.
# In development the Vite dev server serves the UI and proxies /api here instead.
if settings.frontend_dist.is_dir():
    app.mount("/assets", StaticFiles(directory=settings.frontend_dist / "assets"), name="assets")

    @app.get("/{spa_path:path}", include_in_schema=False)
    def spa(spa_path: str) -> FileResponse:
        if spa_path.startswith("api/"):
            raise HTTPException(404, "Not found")
        return FileResponse(settings.frontend_dist / "index.html")
