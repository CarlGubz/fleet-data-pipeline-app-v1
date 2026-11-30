"""Optional MCP server: exposes the pipeline to MCP clients (Claude Desktop, Claude Code, ...).

The web app does NOT need this — the FastAPI backend calls the agents in-process. This is a
thin second front door onto the same orchestrator, for agentic use ("normalize this workbook
and tell me what the validator rejected").

Run (stdio):   python -m app.mcp_server        (from backend/)

Claude Code / Desktop config:
    {"mcpServers": {"fleet-pipeline": {"command": "python", "args": ["-m", "app.mcp_server"],
                                       "cwd": "<repo>/backend"}}}
"""
from __future__ import annotations

from pathlib import Path

from mcp.server.mcpserver import MCPServer  # mcp>=2 (FastMCP in mcp 1.x)

from . import agent_registry
from .config import settings
from .orchestrator import RunRequest, execute_run, initial_state, list_run_files, new_run_id
from .store import store

mcp = MCPServer("fleet-pipeline")


@mcp.tool()
def list_customers() -> list[dict]:
    """Onboarded customer profiles usable as customer_id."""
    return agent_registry.customer_catalog()


@mcp.tool()
def run_pipeline(
    file_paths: list[str],
    customer_id: str = "default",
    use_ai: bool = False,
    input_mode: str = "auto",
) -> dict:
    """Run normalize -> enrich -> validate on local file(s) and wait for the result.

    file_paths: absolute paths of one workbook/CSV, several workbooks to merge, or reference CSVs.
    Returns the final run state (per-step detail, verdict counts) plus the output file list.
    """
    run_id = new_run_id()
    upload_dir = store.run_dir(run_id) / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    inputs = []
    for fp in file_paths:
        src = Path(fp)
        if not src.is_file():
            raise ValueError(f"File not found: {fp}")
        dest = upload_dir / src.name
        dest.write_bytes(src.read_bytes())
        inputs.append(dest)
    req = RunRequest(
        customer_id=customer_id, input_mode=input_mode, input_files=inputs,  # type: ignore[arg-type]
        use_ai=use_ai, enrichment_mode=settings.enrichment_mode,
    )
    store.save(initial_state(run_id, req))
    execute_run(run_id, req)
    state = store.get(run_id)
    return {
        "run": state.model_dump(mode="json"),
        "files": [f.model_dump() for f in list_run_files(run_id)],
        "folder": str(store.run_dir(run_id)),
    }


@mcp.tool()
def get_run(run_id: str) -> dict:
    """Fetch the state of a previous run."""
    state = store.get(run_id)
    if state is None:
        raise ValueError(f"Run {run_id!r} not found")
    return state.model_dump(mode="json")


@mcp.tool()
def list_runs(limit: int = 20) -> list[dict]:
    """Most recent runs (id, status, customer, created_at)."""
    return [
        {"run_id": s.run_id, "status": s.status, "customer_id": s.customer_id, "created_at": s.created_at}
        for s in store.list()[:limit]
    ]


if __name__ == "__main__":
    mcp.run()
