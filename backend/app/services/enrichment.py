"""AMT Snowflake enrichment — the call out to the Azure Function.

The enrichment step is NOT part of either agent. Between the two agents the pipeline must
join the normalizer's partial NEO/LAO CSV against AMT Snowflake master data (asset identity,
parts, supply source, commercial status), joining on the ``AMTKey`` column the normalizer
appends to every row. That join lives in a separate Azure Function.

THE REAL FUNCTION IS NOT CONNECTED YET. This module is the standby placeholder:

  * ``MockEnrichmentClient``           (ENRICHMENT_MODE=mock, default) — passes the partial
                                       CSV through unchanged as ``<DS>_enriched.csv`` so the
                                       whole pipeline can run end-to-end today. The validator
                                       will (correctly) flag every row that still lacks
                                       enrichment-target fields.
  * ``AzureFunctionEnrichmentClient``  (ENRICHMENT_MODE=azure_function) — wired HTTP client.
                                       Request/response shapes below are an ASSUMED contract
                                       modelled on the hand-off payload the validator already
                                       accepts. Adjust ``_build_payload`` / ``_parse_response``
                                       (the only two places that know the wire format) once the
                                       function's real contract is available.

Hand-off shape (response; identical to what enrichment-validator's ``_normalize_request``
consumes, so it can be passed to the validator verbatim):

    {"CorrelationId": "...", "Container": "fmg-outbound",
     "EnrichedFile": "<run>/NEO_enriched.csv", "ExceptionFile": "<run>/NEO_exceptions.csv",
     "CsvRows": 9296, "SnowflakeRows": 11514, "MatchedRows": 2406, "ExceptionRows": 6890}

Two ways the enriched data can come back:
  1. Inline  — response also carries ``EnrichedCsvBase64``; it is written to the run folder.
  2. By blob — response only names ``Container``/``EnrichedFile`` (the function wrote it to
     Blob Storage); the validator then reads it from there (needs STORAGE_BACKEND=azure_blob).
"""
from __future__ import annotations

import base64
import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Protocol

from ..config import AppSettings, settings as app_settings


@dataclass
class EnrichmentResult:
    mode: str
    handoff: dict[str, Any]
    # Local enriched CSV when available; None when the enriched file only exists in Blob Storage.
    enriched_path: Optional[Path] = None
    placeholder: bool = False
    notes: list[str] = field(default_factory=list)


class EnrichmentClient(Protocol):
    def enrich(self, *, run_id: str, dataset_type: str, partial_csv: Path, run_dir: Path) -> EnrichmentResult: ...


class EnrichmentError(RuntimeError):
    pass


def _count_rows(path: Path) -> int:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return max(sum(1 for _ in csv.reader(fh)) - 1, 0)


class MockEnrichmentClient:
    """Standby placeholder — no Snowflake call. See module docstring."""

    def enrich(self, *, run_id: str, dataset_type: str, partial_csv: Path, run_dir: Path) -> EnrichmentResult:
        enriched = run_dir / f"{dataset_type}_enriched.csv"
        enriched.write_bytes(partial_csv.read_bytes())
        return EnrichmentResult(
            mode="mock",
            placeholder=True,
            enriched_path=enriched,
            handoff={
                "CorrelationId": run_id,
                "EnrichedFile": enriched.name,
                "CsvRows": _count_rows(enriched),
                "SnowflakeRows": 0,
                "MatchedRows": 0,
                "ExceptionRows": 0,
            },
            notes=[
                "PLACEHOLDER: no AMT Snowflake enrichment was performed; the normalized CSV was "
                "passed through unchanged. Set ENRICHMENT_MODE=azure_function to call the real function."
            ],
        )


class AzureFunctionEnrichmentClient:
    def __init__(self, cfg: AppSettings):
        if not cfg.enrichment_function_url:
            raise EnrichmentError("ENRICHMENT_MODE=azure_function but ENRICHMENT_FUNCTION_URL is not set")
        self.cfg = cfg

    # ---- wire format: the only two methods to touch once the real contract is known ----

    def _build_payload(self, run_id: str, dataset_type: str, partial_csv: Path) -> dict:
        # ASSUMED request shape. Sent inline (base64) so it works without shared Blob storage;
        # if the function instead expects a blob reference, send {"Container", "CsvFile"} here.
        return {
            "CorrelationId": run_id,
            "DatasetType": dataset_type,
            "CsvFileName": partial_csv.name,
            "CsvContentBase64": base64.b64encode(partial_csv.read_bytes()).decode("ascii"),
        }

    def _parse_response(self, body: dict, run_id: str, dataset_type: str, run_dir: Path) -> EnrichmentResult:
        handoff = {k: v for k, v in body.items() if k != "EnrichedCsvBase64"}
        handoff.setdefault("CorrelationId", run_id)
        inline = body.get("EnrichedCsvBase64")
        if inline:
            enriched = run_dir / f"{dataset_type}_enriched.csv"
            enriched.write_bytes(base64.b64decode(inline))
            handoff["EnrichedFile"] = enriched.name
            handoff.pop("Container", None)  # now a local file, not a blob
            return EnrichmentResult(mode="azure_function", handoff=handoff, enriched_path=enriched)
        if body.get("Container") and body.get("EnrichedFile"):
            return EnrichmentResult(
                mode="azure_function", handoff=handoff, enriched_path=None,
                notes=["Enriched file is in Blob Storage; the validator will read it from there."],
            )
        raise EnrichmentError(
            "Enrichment function response has neither 'EnrichedCsvBase64' nor 'Container'+'EnrichedFile'"
        )

    # -------------------------------------------------------------------------------------

    def enrich(self, *, run_id: str, dataset_type: str, partial_csv: Path, run_dir: Path) -> EnrichmentResult:
        import httpx

        headers = {"Content-Type": "application/json"}
        if self.cfg.enrichment_function_key:
            headers["x-functions-key"] = self.cfg.enrichment_function_key
        try:
            resp = httpx.post(
                self.cfg.enrichment_function_url,
                json=self._build_payload(run_id, dataset_type, partial_csv),
                headers=headers,
                timeout=self.cfg.enrichment_timeout_s,
            )
            resp.raise_for_status()
            body = resp.json()
        except httpx.HTTPError as exc:
            raise EnrichmentError(f"Enrichment function call failed: {exc}") from exc
        except ValueError as exc:
            raise EnrichmentError(f"Enrichment function returned non-JSON: {exc}") from exc
        return self._parse_response(body, run_id, dataset_type, run_dir)


def get_enrichment_client(mode: Optional[str] = None, cfg: AppSettings = app_settings) -> EnrichmentClient:
    mode = (mode or cfg.enrichment_mode).lower()
    if mode == "mock":
        return MockEnrichmentClient()
    if mode == "azure_function":
        return AzureFunctionEnrichmentClient(cfg)
    raise EnrichmentError(f"Unknown enrichment mode {mode!r} (expected 'mock' or 'azure_function')")
