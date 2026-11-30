import base64
from dataclasses import replace

import pytest

from app.config import settings
from app.services.enrichment import (
    AzureFunctionEnrichmentClient,
    EnrichmentError,
    MockEnrichmentClient,
    get_enrichment_client,
)


def _csv(tmp_path, rows=2):
    p = tmp_path / "NEO-partial.csv"
    p.write_text("AssetName,AMTKey\n" + "".join(f"A{i},K{i}\n" for i in range(rows)), encoding="utf-8")
    return p


def test_mock_passes_csv_through(tmp_path):
    partial = _csv(tmp_path, rows=3)
    res = MockEnrichmentClient().enrich(run_id="r1", dataset_type="NEO", partial_csv=partial, run_dir=tmp_path)
    assert res.placeholder and res.mode == "mock"
    assert res.enriched_path == tmp_path / "NEO_enriched.csv"
    assert res.enriched_path.read_bytes() == partial.read_bytes()
    assert res.handoff["CsvRows"] == 3 and res.handoff["CorrelationId"] == "r1"


def test_azure_client_requires_url():
    with pytest.raises(EnrichmentError):
        get_enrichment_client("azure_function", replace(settings, enrichment_function_url=""))


def test_unknown_mode():
    with pytest.raises(EnrichmentError):
        get_enrichment_client("nope")


def _azure():
    return AzureFunctionEnrichmentClient(replace(settings, enrichment_function_url="https://example.invalid/api/enrich"))


def test_azure_parse_inline_response(tmp_path):
    body = {"CsvRows": 2, "MatchedRows": 2, "EnrichedCsvBase64": base64.b64encode(b"a,b\n1,2\n").decode()}
    res = _azure()._parse_response(body, "r1", "LAO", tmp_path)
    assert res.enriched_path.read_bytes() == b"a,b\n1,2\n"
    assert "EnrichedCsvBase64" not in res.handoff and res.handoff["EnrichedFile"] == "LAO_enriched.csv"


def test_azure_parse_blob_response(tmp_path):
    body = {"Container": "fmg-outbound", "EnrichedFile": "run/NEO_enriched.csv"}
    res = _azure()._parse_response(body, "r1", "NEO", tmp_path)
    assert res.enriched_path is None and res.handoff["Container"] == "fmg-outbound"


def test_azure_parse_rejects_unusable_response(tmp_path):
    with pytest.raises(EnrichmentError):
        _azure()._parse_response({"CsvRows": 1}, "r1", "NEO", tmp_path)


def test_azure_payload_is_base64(tmp_path):
    partial = _csv(tmp_path)
    payload = _azure()._build_payload("r1", "NEO", partial)
    assert base64.b64decode(payload["CsvContentBase64"]) == partial.read_bytes()
    assert payload["DatasetType"] == "NEO"
