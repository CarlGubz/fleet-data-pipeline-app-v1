from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

RunStatus = Literal["queued", "running", "succeeded", "failed"]
StepStatus = Literal["pending", "running", "succeeded", "failed", "skipped"]
InputMode = Literal["auto", "single", "workbooks", "reference_files"]
EnrichmentMode = Literal["mock", "azure_function"]


class Step(BaseModel):
    name: Literal["normalize", "enrich", "validate"]
    label: str
    status: StepStatus = "pending"
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    # Free-form, JSON-safe result of the step. For enrich/validate it is keyed by dataset ("NEO"/"LAO").
    detail: dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None


class RunState(BaseModel):
    run_id: str
    status: RunStatus = "queued"
    customer_id: str = "default"
    customer_name: Optional[str] = None
    input_mode: InputMode = "auto"
    input_files: list[str] = Field(default_factory=list)
    reference_files: dict[str, str] = Field(default_factory=dict)  # dataset -> uploaded file name
    use_ai: bool = True
    enrichment_mode: EnrichmentMode = "mock"
    created_at: str
    finished_at: Optional[str] = None
    datasets: list[str] = Field(default_factory=list)  # which of NEO/LAO the normalizer produced
    steps: list[Step]
    error: Optional[str] = None


class RunFile(BaseModel):
    path: str  # relative to the run folder, posix separators
    size: int
    category: Literal["partial", "enriched", "validated", "exceptions", "other"]
    dataset: Optional[str] = None


class CustomerOut(BaseModel):
    id: str
    name: str
