"""API + orchestration tests. The agents themselves are stubbed (they are tested in their own
repos); what's under test here is the wiring between them."""
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import agent_registry
from app.main import app


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _wait(client, run_id, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = client.get(f"/api/runs/{run_id}").json()
        if st["status"] not in ("queued", "running"):
            return st
        time.sleep(0.1)
    raise AssertionError("run did not finish")


@pytest.fixture
def fake_agents(monkeypatch):
    calls = {"validator": []}

    def normalizer(request):
        part = Path(request["output_dir"]) / request["run_id"] / "PartialFiles"
        part.mkdir(parents=True, exist_ok=True)
        neo = part / f"{request['run_id']}-X-NEO-partial.csv"
        neo.write_text("AssetName,AMTKey\nA1,K1\n", encoding="utf-8")
        return {"status": "succeeded", "customer_name": "X", "mapping_report": {"row_counts": {"NEO": 1}},
                "outputs": {"NEO": str(neo)}}

    def validator(request):
        calls["validator"].append(request)
        out = Path(request["input"]["path"]).parent / "NEO-final.csv"
        out.write_text("AssetName,ValidationVerdict\nA1,REJECTED\n", encoding="utf-8")
        return {"status": "succeeded", "summary": {"row_count": 1, "verdict_counts": {"REJECTED": 1}},
                "output_csv_path": str(out), "exception_csv_path": str(out.with_name("NEO-exceptions.csv"))}

    monkeypatch.setattr(agent_registry, "run_normalizer", normalizer)
    monkeypatch.setattr(agent_registry, "run_validator", validator)
    return calls


def test_health_and_customers(client):
    assert client.get("/api/health").json()["status"] == "ok"
    ids = {c["id"] for c in client.get("/api/customers").json()}
    assert {"default", "bhp", "thiess"} <= ids


def test_rejects_unknown_customer(client):
    r = client.post("/api/runs", data={"customer_id": "nobody"}, files=[("files", ("a.csv", b"x\n"))])
    assert r.status_code == 422


def test_pipeline_happy_path(client, fake_agents):
    r = client.post(
        "/api/runs",
        data={"customer_id": "default", "use_ai": "false"},
        files=[("files", ("in.xlsx", b"fake")), ("reference_neo", ("ref.csv", b"AssetName\nA1\n"))],
    )
    assert r.status_code == 202
    st = _wait(client, r.json()["run_id"])
    assert st["status"] == "succeeded", st
    assert [s["status"] for s in st["steps"]] == ["succeeded"] * 3
    assert st["datasets"] == ["NEO"]
    assert st["steps"][1]["detail"]["NEO"]["placeholder"] is True
    assert st["steps"][2]["detail"]["NEO"]["validated_file"] == "NEO-final.csv"

    req = fake_agents["validator"][0]
    assert req["dataset_type"] == "NEO" and req["use_ai"] is False
    assert req["input"]["path"].endswith("NEO_enriched.csv")
    assert req["reference"]["path"].endswith("ref.csv")

    files = {f["path"]: f["category"] for f in client.get(f"/api/runs/{st['run_id']}/files").json()}
    assert files["NEO_enriched.csv"] == "enriched" and files["NEO-final.csv"] == "validated"
    prev = client.get(f"/api/runs/{st['run_id']}/preview", params={"path": "NEO-final.csv"}).json()
    assert prev["rows"] == [{"AssetName": "A1", "ValidationVerdict": "REJECTED"}]


def test_normalizer_failure_skips_later_steps(client, monkeypatch):
    monkeypatch.setattr(agent_registry, "run_normalizer", lambda req: {"status": "failed", "error": "ValueError: bad sheet"})
    r = client.post("/api/runs", files=[("files", ("in.xlsx", b"fake"))])
    st = _wait(client, r.json()["run_id"])
    assert st["status"] == "failed" and "bad sheet" in st["error"]
    assert [s["status"] for s in st["steps"]] == ["failed", "skipped", "skipped"]


def test_file_download_blocks_traversal(client, fake_agents):
    r = client.post("/api/runs", files=[("files", ("in.xlsx", b"fake"))])
    run_id = _wait(client, r.json()["run_id"])["run_id"]
    assert client.get(f"/api/runs/{run_id}/files/NEO-final.csv").status_code == 200
    assert client.get(f"/api/runs/{run_id}/preview", params={"path": "../../../etc/passwd"}).status_code == 404
    assert client.get("/api/runs/does-not-exist").status_code == 404
