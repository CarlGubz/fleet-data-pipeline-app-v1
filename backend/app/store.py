"""Tiny file-backed run store: one ``run.json`` per run folder.

Good enough for a single-process deployment; swap for a DB/queue if the API is ever
scaled horizontally (the orchestrator only needs get/update).
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Optional

from .config import settings
from .models import RunState

RUN_FILE = "run.json"


class RunStore:
    def __init__(self, runs_dir: Path):
        self.runs_dir = runs_dir
        self._lock = threading.RLock()

    def run_dir(self, run_id: str) -> Path:
        return self.runs_dir / run_id

    def _path(self, run_id: str) -> Path:
        return self.run_dir(run_id) / RUN_FILE

    def save(self, state: RunState) -> None:
        with self._lock:
            path = self._path(state.run_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(state.model_dump_json(indent=2), encoding="utf-8")
            tmp.replace(path)

    def get(self, run_id: str) -> Optional[RunState]:
        path = self._path(run_id)
        with self._lock:
            if not path.is_file():
                return None
            return RunState.model_validate_json(path.read_text(encoding="utf-8"))

    def update(self, run_id: str, fn: Callable[[RunState], None]) -> RunState:
        with self._lock:
            state = self.get(run_id)
            if state is None:
                raise KeyError(run_id)
            fn(state)
            self.save(state)
            return state

    def list(self) -> list[RunState]:
        states = []
        with self._lock:
            for p in self.runs_dir.glob(f"*/{RUN_FILE}"):
                try:
                    states.append(RunState.model_validate_json(p.read_text(encoding="utf-8")))
                except Exception:
                    continue
        return sorted(states, key=lambda s: s.created_at, reverse=True)

    def fail_interrupted(self) -> int:
        """Called on startup: runs left queued/running by a previous process can never finish."""

        def _fail(st: RunState) -> None:
            st.status = "failed"
            st.error = "Interrupted by a server restart"
            for step in st.steps:
                if step.status == "running":
                    step.status, step.error = "failed", "Interrupted by a server restart"
                elif step.status == "pending":
                    step.status = "skipped"

        stale = [s.run_id for s in self.list() if s.status in ("queued", "running")]
        for run_id in stale:
            self.update(run_id, _fail)
        return len(stale)


store = RunStore(settings.runs_dir)
