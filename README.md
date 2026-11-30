# Fleet Data Pipeline — Integrated Web App

One web app that runs the whole fleet maintenance-strategy data pipeline end to end:

```
 customer workbook(s) ──▶ 1. NORMALIZE & MAP ──▶ 2. ENRICH ──────────────▶ 3. VALIDATE ──▶ verdict per row
                          normalizer-mapper        AMT Snowflake              enrichment-validator
                          agent                    (Azure Function,           agent
                                                    placeholder for now)
```

- **Frontend:** React + TypeScript (Vite) in [`frontend/`](frontend/)
- **Backend:** FastAPI (Python) in [`backend/`](backend/). It orchestrates the two agents in-process and calls the enrichment Azure Function.
- **Agents:** vendored copies of `normalizer-mapper-agent-latest` and `enrichment-validator-agent` in [`backend/agents/`](backend/agents/). The source repositories were only read, never modified.
- **MCP (optional):** [`backend/app/mcp_server.py`](backend/app/mcp_server.py) exposes the same pipeline as MCP tools. The web app does not depend on it.

---

## Contents

1. [How the two source projects work](#1-how-the-two-source-projects-work)
2. [Architecture](#2-architecture)
3. [Repository layout](#3-repository-layout)
4. [Quick start](#4-quick-start)
5. [Configuration](#5-configuration)
6. [Using the web app](#6-using-the-web-app)
7. [Snowflake enrichment (Azure Function) placeholder](#7-snowflake-enrichment-azure-function-placeholder)
8. [Outputs and the run folder](#8-outputs-and-the-run-folder)
9. [REST API reference](#9-rest-api-reference)
10. [MCP server (optional)](#10-mcp-server-optional)
11. [How the agents are integrated](#11-how-the-agents-are-integrated)
12. [Testing](#12-testing)
13. [Deployment](#13-deployment)
14. [Troubleshooting](#14-troubleshooting)
15. [Known limitations and next steps](#15-known-limitations-and-next-steps)

---

## 1. How the two source projects work

### 1.1 normalizer-mapper agent (`normalizer-mapper-agent-latest`)

It turns a customer's own maintenance-planning workbook into the dealer's two canonical datasets:

| Dataset | Meaning |
|---|---|
| **NEO** | New/forecast maintenance tasks (strategy dates, components, modifiers) |
| **LAO** | Life-of-asset / component-history tasks |

How it works (`agent.run_agent(request) -> dict`):

1. **Sheet detection.** It finds which sheet plays which role (LTP, Measurement Points, …). Each customer has a profile in `config/customers/<id>.json`. The `default` profile auto-detects the customer from the file name or sheet names (`core/settings.detect_prompt_variant`).
2. **Column mapping.** Deterministic name and value scoring, with optional LLM refinement for low-confidence columns (`core/llm_mapper.py`; OpenAI, Foundry or Anthropic; off when `USE_LLM=false`).
3. **Normalization and enrichment from cross-references.** Uses the bundled AMT cross-reference CSVs (`prompts/cross-references/`).
4. **Audits.** It splits rows into companion files: `*_Exceptions` (missing or gibberish critical fields), `ExcludedComponents` (business-rule keyword filter) and `DuplicateDates` (keep-latest-date de-duplication).
5. **Output.** Every row gets a per-row `ConfidenceScore` and an **`AMTKey`** (AssetName + ComponentCode + ModifierCode), which is the join key for the Snowflake step.

There are three input shapes: `input` (one workbook or CSV), `workbooks` (several Excel files merged into ONE NEO/LAO) and `reference_files` (standalone CSVs, with the role detected per file).
Output: `<run_id>/PartialFiles/<run_id>-<Customer>-NEO-partial.csv`, `…-LAO-partial.csv` and the companion files.

### 1.2 enrichment-validator agent (`enrichment-validator-agent`)

This is the **quality gate after enrichment**. It does not enrich anything itself.

How it works (`agent.run_validation_agent(request) -> dict`):

1. **Deterministic rule engine** (`src/rules_engine.py`, BR-01…BR-37; see `BUSINESS_RULES.md`). It checks completeness, value domains, formats, cross-field consistency, referential integrity against an optional AMT reference CSV (BR-26…28), and the focus fields (ComponentCode, ModifierCode, strategy dates).
2. **Optional AI plausibility layer** (`src/ai_reasoning.py`). It calls the Foundry model gateway and adds semantic judgment. It needs `PROJECT_ENDPOINT` and `MODEL_DEPLOYMENT_NAME`; without them the deterministic score stands alone.
3. **Scoring** (`src/confidence_scoring.py`). Each row gets a `PosteriorConfidenceScore` and a `ValidationVerdict`: `AUTO_APPROVED` (≥ 0.85), `NEEDS_REVIEW` (0.60–0.849) or `REJECTED` (< 0.60).
4. **Output.** `NEO-final.csv` (every row plus verdict columns) and `NEO-exceptions.csv` (REJECTED rows only, with `ExceptionFields`/`ExceptionReason`). Both are written **next to the input**. If the input sits in a `PartialFiles` folder, they go one level up.

The validator also accepts the **hand-off payload of the upstream enrichment step** verbatim (`CorrelationId`, `Container`, `EnrichedFile`, …). The enrichment placeholder in this app is built around that same shape.

### 1.3 The gap between them

The normalizer produces *partial* NEO/LAO rows. The validator expects *enriched* rows, with branch, site, fleet, customer, part numbers, supply source and sales status filled in from AMT Snowflake. That enrichment is a **separate Azure Function**. This app calls it between the two agents. For now the call goes to a standby placeholder (see §7).

---

## 2. Architecture

```
┌──────────────────────────── Browser ────────────────────────────┐
│  React + TS (Vite)                                               │
│  upload form · run history · step timeline · verdicts · CSV view │
└───────────────┬──────────────────────────────────────────────────┘
                │  /api/*  (JSON + multipart)       polls GET /api/runs/{id}
┌───────────────▼──────────────────────────────────────────────────┐
│  FastAPI  (backend/app/main.py)                                  │
│   POST /api/runs ─▶ save uploads ─▶ ThreadPoolExecutor ─┐        │
│                                                         ▼        │
│  Orchestrator (backend/app/orchestrator.py) — plain sequential   │
│   ┌──────────────┐   ┌───────────────────────┐   ┌─────────────┐ │
│   │ 1 normalize  │──▶│ 2 enrich (per NEO/LAO) │──▶│ 3 validate  │ │
│   │ run_agent()  │   │ EnrichmentClient       │   │ run_valida- │ │
│   │ (in-process) │   │  mock | azure_function │   │ tion_agent()│ │
│   └──────┬───────┘   └──────────┬────────────┘   └──────┬──────┘ │
│          │                      │ HTTPS (x-functions-key)│        │
│  agent_registry.py loads both   ▼                        │        │
│  vendored agents side by side   Azure Function ─▶ AMT Snowflake  │
│                                                                  │
│  RunStore: data/runs/<run_id>/run.json  (state of every step)    │
└──────────────────────────────────────────────────────────────────┘
          ▲
          │ stdio (optional)
   MCP client ──▶ backend/app/mcp_server.py (same orchestrator)
```

**Design choices**

- **Simple orchestration on purpose.** There are three steps, called as plain function calls in order. There is no workflow engine and no message bus. The first failing step fails the run and marks the later steps `skipped`. Each step's result is saved to `run.json`, so the UI can show progress and results survive a restart.
- **Agents run in-process.** Both agents are transport-agnostic `dict -> dict` callables, so the backend imports them directly. Their own hosting surfaces (Azure Function, Foundry Hosted Agent, CLI) were left out of the vendored copies.
- **Asynchronous runs.** A run can take seconds or minutes, especially with the LLM or AI layers on. `POST /api/runs` returns `202` straight away, and the UI polls. Concurrency is capped by `MAX_CONCURRENT_RUNS`.
- **One run folder per run.** It holds the uploads, the normalizer output, the enriched CSV and the validator output. The two agents' own folder conventions already line up, so no files are copied between steps (see §8).

---

## 3. Repository layout

```
fleet-data-pipeline-app/
├── README.md                     this file
├── Dockerfile                    single image: builds UI, serves UI + API from FastAPI
├── docker-compose.yml
├── scripts/sync_agents.sh        refresh vendored agents from their upstream repos
├── backend/
│   ├── requirements.txt          web app + both agents' dependencies
│   ├── .env.example              every setting (copy to backend/.env)
│   ├── app/
│   │   ├── main.py               FastAPI app + routes (+ serves frontend/dist in production)
│   │   ├── config.py             settings; loads backend/.env BEFORE agents are imported
│   │   ├── agent_registry.py     loads both vendored agents side by side
│   │   ├── orchestrator.py       normalize → enrich → validate
│   │   ├── services/enrichment.py  Snowflake Azure Function client + placeholder
│   │   ├── store.py              file-backed run state (run.json)
│   │   ├── models.py             Pydantic models (mirrored in frontend/src/types.ts)
│   │   └── mcp_server.py         optional MCP server
│   ├── agents/                   VENDORED, UNMODIFIED copies (runtime code only)
│   │   ├── normalizer_mapper/    agent.py, core/, config/customers/, prompts/
│   │   └── enrichment_validator/ agent.py, src/, prompts/, BUSINESS_RULES.md
│   ├── tests/                    pytest: API, orchestration, enrichment client
│   └── data/                     runtime: runs/<run_id>/... (git-ignored)
└── frontend/
    ├── package.json, vite.config.ts, tsconfig.json, index.html
    └── src/
        ├── App.tsx               layout, health badges, polling
        ├── api.ts                typed API client
        ├── types.ts              API types
        └── components/           NewRunForm, RunList, RunDetail, CsvPreviewTable, StatusPill
```

---

## 4. Quick start

### Prerequisites

- Python **3.12+** (tested on 3.14) and Node.js **20+** (tested on 24)
- Optional: Docker
- Optional, for the AI layers: an OpenAI key, or a Foundry project plus `az login`

### 4.1 Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                    # defaults: no LLM, placeholder enrichment, local storage
uvicorn app.main:app --reload --port 8000
```

Check it: `curl http://localhost:8000/api/health`. The interactive API docs are at http://localhost:8000/docs.

### 4.2 Frontend (development)

```bash
cd frontend
npm install
npm run dev                              # http://localhost:5173  (proxies /api → :8000)
```

To proxy to a backend on a different port, run `VITE_API_PROXY=http://127.0.0.1:8011 npm run dev`.

### 4.3 Production (single process)

```bash
cd frontend && npm run build             # → frontend/dist
cd ../backend && uvicorn app.main:app --host 0.0.0.0 --port 8000
# FastAPI now serves the UI at http://localhost:8000/ and the API at /api
```

### 4.4 Docker

```bash
cp backend/.env.example backend/.env     # edit as needed
docker compose up --build                # http://localhost:8000
```

Run data is kept in the `pipeline-data` volume (`/data` in the container).

---

## 5. Configuration

All configuration is environment variables. `backend/.env` is loaded at startup, and real environment variables take precedence. **Both agents read their settings from the same environment**, so one `.env` configures everything. The full annotated list is in [`backend/.env.example`](backend/.env.example).

| Variable | Default | Used by | Purpose |
|---|---|---|---|
| `DATA_DIR` | `backend/data` | app | Root for run folders (`<DATA_DIR>/runs/<run_id>/`) |
| `CORS_ORIGINS` | `http://localhost:5173,…` | app | Allowed browser origins when the UI is on another origin |
| `MAX_CONCURRENT_RUNS` | `2` | app | Pipeline worker threads |
| `FRONTEND_DIST` | `../frontend/dist` | app | Built UI to serve at `/` (served only if the folder exists) |
| `ENRICHMENT_MODE` | `mock` | app | `mock` (placeholder) or `azure_function` |
| `ENRICHMENT_FUNCTION_URL` | — | app | Azure Function endpoint (required for `azure_function`) |
| `ENRICHMENT_FUNCTION_KEY` | — | app | Sent as the `x-functions-key` header |
| `ENRICHMENT_TIMEOUT_S` | `300` | app | HTTP timeout for the function call |
| `VALIDATOR_USE_AI` | `true` | app | Default for the `use_ai` form field |
| `USE_LLM` | `true` (agent default) | normalizer | LLM refinement of column mappings; `.env.example` sets `false` |
| `MODEL_PROVIDER` | `openai` | normalizer | `openai` \| `foundry` \| `anthropic` |
| `OPENAI_API_KEY`, `OPENAI_MODEL`, `OPENAI_ESCALATION_MODEL`, `OPENAI_REASONING_EFFORT` | — | normalizer | OpenAI provider |
| `FOUNDRY_PROJECT_ENDPOINT` | — | normalizer | Foundry provider (Entra ID auth) |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | — | normalizer | Anthropic provider (needs `pip install anthropic`) |
| `CROSS_REFERENCE_BLOB_CONTAINER` | — | normalizer | Load cross-reference CSVs from Blob instead of the bundled copies |
| `PROJECT_ENDPOINT`, `MODEL_DEPLOYMENT_NAME`, `REASONING_EFFORT` | — | validator | Foundry model for the AI plausibility layer |
| `STORAGE_BACKEND` | `local` | both agents | `local` or `azure_blob` |
| `AZURE_STORAGE_CONNECTION_STRING` / `AZURE_STORAGE_ACCOUNT_URL`, `OUTPUT_CONTAINER` | — | both agents | Blob auth and fallback container |

`GET /api/health` reports which optional layers are actually usable with the current environment. The UI header shows the same information as badges.

> Leave `STORAGE_BACKEND=local` for the web app. In `azure_blob` mode the agents write outputs to Blob Storage, and the run-folder file listing and preview in the UI only show local files.

---

## 6. Using the web app

1. **New run** (left panel):
   - **Customer file(s).** One workbook or CSV, several workbooks to merge, or several reference CSVs.
   - **Customer profile.** `default` auto-detects the customer from the file name or sheets. Choose a profile (BHP, Thiess, Macmahon, MACA, FMG, Rio Tinto) to force one.
   - **Display name.** Optional. It is the customer name embedded in output file names.
   - **Input mode.** `Auto-detect` picks *single* for one file, *merge workbooks* for several Excel files, and *reference CSVs* for several CSVs.
   - **Validation & enrichment options.** Toggle the validator AI layer, override the enrichment mode for this run, and optionally upload an AMT **reference CSV** per dataset. A reference CSV enables the validator's referential-integrity rules BR-26…28.
2. Click **Run pipeline**. The run appears in **History** and the detail view opens.
3. The **detail view** has these parts:
   - **Step timeline** shows each step's status, duration and any error.
   - **1 · Normalize & map** shows the detected prompt variant, whether the LLM was used, matched sheets, NEO/LAO row counts (exceptions, duplicates, excluded), mean column and row confidence, warnings, and the full column-mapping table per dataset.
   - **2 · Enrich** shows the enrichment hand-off counts (CSV rows, Snowflake rows, matched). A **warning banner appears while the placeholder is active**.
   - **3 · Validate** shows a verdict distribution bar per dataset (auto-approved / needs review / rejected).
   - **Output files** lists every CSV with its stage tag, a **Preview** button (first 100 rows, verdict and exception columns first) and a **Download** button.

---

## 7. Snowflake enrichment (Azure Function) placeholder

The enrichment client is in [`backend/app/services/enrichment.py`](backend/app/services/enrichment.py). It is selected by `ENRICHMENT_MODE`, or per run with the `enrichment_mode` form field.

### 7.1 `mock` (default): standby placeholder

The client copies `PartialFiles/…-NEO-partial.csv` to `NEO_enriched.csv` unchanged. It returns a hand-off with `SnowflakeRows: 0`, `MatchedRows: 0` and `placeholder: true`.

**What to expect:** the validator **rejects every row**. This is correct behaviour, not a bug. Without enrichment, the enrichment-target fields (BranchCode, SiteCode, FleetCode, CustomerCode, part numbers, …) are blank, and rules BR-01…BR-09 flag them. This matches the validator's own calibration: un-enriched `NEO.csv` gives 100% `REJECTED`. The pipeline, UI and outputs are fully usable for testing in this mode.

### 7.2 `azure_function`: the real call (to be connected)

Set:

```env
ENRICHMENT_MODE=azure_function
ENRICHMENT_FUNCTION_URL=https://<funcapp>.azurewebsites.net/api/<route>
ENRICHMENT_FUNCTION_KEY=<function key>
```

For each dataset the normalizer produced, the backend sends **one POST**.

**Request (assumed contract):**

```json
{
  "CorrelationId": "20261002-131919-11eeca",
  "DatasetType": "NEO",
  "CsvFileName": "20261002-131919-11eeca-FMG-NEO-partial.csv",
  "CsvContentBase64": "<base64 of the partial CSV — join on its AMTKey column>"
}
```

**Response.** This is the same hand-off shape the validator already accepts, plus one of two ways to deliver the data:

```json
{
  "CorrelationId": "20261002-131919-11eeca",
  "CsvRows": 9296, "SnowflakeRows": 11514, "MatchedRows": 2406, "ExceptionRows": 6890,

  "EnrichedCsvBase64": "<base64 enriched CSV>"            // option A: inline → saved as NEO_enriched.csv
  // or
  "Container": "fmg-outbound",                            // option B: function wrote it to Blob;
  "EnrichedFile": "20261002-131919-11eeca/NEO_enriched.csv" // validator reads it (needs STORAGE_BACKEND=azure_blob)
}
```

### 7.3 Connecting the real function

The request and response shapes above are **assumptions**. The real function's contract was not available when this was written. Only two methods know the wire format:

- `AzureFunctionEnrichmentClient._build_payload()` builds the request.
- `AzureFunctionEnrichmentClient._parse_response()` maps the response to an `EnrichmentResult`.

Change those two methods to match the function's actual contract. For example, if it expects a blob reference instead of inline content, send `{"Container": …, "CsvFile": …}`. Nothing else in the orchestrator, UI or validator needs to change. Unit tests for both methods are in `backend/tests/test_enrichment.py`.

The enriched CSV must keep the normalizer's columns, including `AssetName`, `ComponentCode`, `ModifierCode` and the strategy dates, and add the enrichment fields described in the validator's `BUSINESS_RULES.md`. Otherwise the validator will report them as blank.

---

## 8. Outputs and the run folder

Everything one run produces is in `DATA_DIR/runs/<run_id>/`:

```
20261002-131919-11eeca/
├── run.json                                   run + step state (what the UI shows)
├── uploads/                                   files exactly as uploaded (sanitized names)
├── PartialFiles/                              ── step 1: normalizer-mapper agent
│   ├── <run>-<Customer>-NEO-partial.csv            NEO (input to enrichment)
│   ├── <run>-<Customer>-LAO-partial.csv            LAO (input to enrichment)
│   ├── <run>-<Customer>-NEO_Exceptions-partial.csv rows missing critical fields
│   ├── <run>-<Customer>-LAO_Exceptions-partial.csv
│   ├── <run>-<Customer>-ExcludedComponents-partial.csv
│   ├── <run>-<Customer>-DuplicateDates-partial.csv
│   └── <run>-<Customer>-Exceptions-partial.csv     normalized source rows (agent writes "Normalized" here)
├── NEO_enriched.csv, LAO_enriched.csv         ── step 2: enrichment (placeholder = pass-through)
├── NEO-final.csv,  LAO-final.csv              ── step 3: validator — every row + verdict columns
└── NEO-exceptions.csv, LAO-exceptions.csv     ── step 3: REJECTED rows + ExceptionFields/ExceptionReason
```

The run id uses the normalizer's own GMT+8 timestamp convention (`YYYYMMDD-HHMMSS-xxxxxx`). It is passed to both agents, so it is also the validator's `run_id`.

Columns the validator adds: `RowId`, `ValidationVerdict`, `PosteriorConfidenceScore`, `FindingCount`, `Findings` (JSON), `AIRationale`.

---

## 9. REST API reference

Interactive docs are at `/docs`, generated by FastAPI.

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/health` | Liveness, enrichment mode, and which AI layers are configured |
| `GET` | `/api/customers` | Customer profiles (`id`, `name`) |
| `POST` | `/api/runs` | Start a run (multipart). Returns `202` with the initial `RunState` |
| `GET` | `/api/runs` | All runs, newest first |
| `GET` | `/api/runs/{run_id}` | One run: status, steps, per-step `detail`, error |
| `GET` | `/api/runs/{run_id}/files` | Output CSVs: `path`, `size`, `category` (`partial`/`enriched`/`validated`/`exceptions`), `dataset` |
| `GET` | `/api/runs/{run_id}/files/{path}` | Download one file |
| `GET` | `/api/runs/{run_id}/preview?path=…&limit=50` | First N rows as JSON (`columns`, `rows`, `total_rows`, `truncated`) |

**`POST /api/runs` form fields**

| Field | Type | Default | Notes |
|---|---|---|---|
| `files` | file, repeatable | **required** | Workbook(s) or CSV(s) |
| `customer_id` | string | `default` | Must be one of `/api/customers` |
| `customer_name` | string | — | Output display name |
| `input_mode` | `auto`\|`single`\|`workbooks`\|`reference_files` | `auto` | |
| `use_ai` | bool | `VALIDATOR_USE_AI` | Validator AI layer |
| `batch_size` | int 1–200 | `20` | Rows per validator AI call |
| `enrichment_mode` | `mock`\|`azure_function` | `ENRICHMENT_MODE` | Per-run override |
| `reference_neo`, `reference_lao` | file | — | AMT reference CSV for BR-26…28 |

**Example**

```bash
curl -F "files=@WorkFile MacMahon - NEW2026.xlsx" -F customer_id=macmahon -F use_ai=false \
     -F "reference_neo=@FMG NEO Aug 26.csv" http://localhost:8000/api/runs
# → {"run_id":"20261002-132445-80cb44","status":"queued",...}

curl http://localhost:8000/api/runs/20261002-132445-80cb44     # poll until succeeded/failed
```

**`RunState.steps[].detail`**

- `normalize`: `input_mode`, `customer_name`, `mapping_report` (the normalizer's full report: `mappings`, `row_counts`, `column_confidence_summary`, `warnings`, `prompt_variant`, …), and `outputs` (run-relative paths).
- `enrich`: `{NEO|LAO: {mode, placeholder, handoff, enriched_file, notes}}`
- `validate`: `{NEO|LAO: {status, summary: {row_count, verdict_counts, exception_count}, validated_file, exceptions_file, reference_used}}`

---

## 10. MCP server (optional)

The same orchestrator is also available to MCP clients, for example Claude Code or Claude Desktop, so an assistant can run the pipeline and reason about the results. It uses stdio transport.

```bash
cd backend && python -m app.mcp_server
```

Client configuration:

```json
{ "mcpServers": { "fleet-pipeline": {
    "command": "<repo>/backend/.venv/Scripts/python",
    "args": ["-m", "app.mcp_server"],
    "cwd": "<repo>/backend" } } }
```

| Tool | Description |
|---|---|
| `list_customers()` | Customer profiles |
| `run_pipeline(file_paths, customer_id="default", use_ai=False, input_mode="auto")` | Runs all three steps synchronously and returns the run state and file list |
| `get_run(run_id)` | State of a run |
| `list_runs(limit=20)` | Recent runs |

Runs started through MCP are stored in the same `DATA_DIR`, so they also appear in the web UI. This needs `mcp>=2.2`; the class is `MCPServer`, which was `FastMCP` in `mcp` 1.x.

---

## 11. How the agents are integrated

**Vendored and unmodified.** `backend/agents/` holds verbatim copies of each agent's runtime code. Left out: tests, test data, docs, `.env` backups, prompt backups, and the Azure Function, Foundry and CLI entry points, none of which are needed in-process. The source repositories were only read.

| Copied from `normalizer-mapper-agent-latest` | Copied from `enrichment-validator-agent` |
|---|---|
| `agent.py`, `core/`, `config/customers/*.json`, `prompts/schema_mapping_prompt.md`, `prompts/appendix.*.md`, `prompts/cross-references/` | `agent.py`, `src/`, `prompts/system_prompt.md`, `BUSINESS_RULES.md` |

**Loading both agents side by side** (`backend/app/agent_registry.py`). Both repos have a top-level `agent.py`, so `import agent` would collide. Each agent's folder is added to `sys.path`, so its own `core.*` and `src.*` imports keep working without edits. Each `agent.py` is then loaded under a unique module name (`normalizer_mapper_agent` and `enrichment_validator_agent`) with `importlib`. `app/config.py` loads `.env` **before** this happens, because both agents read the environment at import time.

**How the steps line up.** The normalizer is called with `output_dir = DATA_DIR/runs` and `run_id = <run_id>`, so its `PartialFiles/` folder lands inside the run folder. The enrichment step writes `NEO_enriched.csv` next to `PartialFiles/`. The validator writes its output next to its input, so `NEO-final.csv` and `NEO-exceptions.csv` land in the same run folder. No copying is needed.

**Updating the agents.** When either upstream repo changes:

```bash
scripts/sync_agents.sh                               # assumes sibling repos
scripts/sync_agents.sh /path/to/normalizer /path/to/validator
cd backend && python -m pytest
```

The vendored copies were taken from `normalizer-mapper-agent-latest@24d6276` and `enrichment-validator-agent@e406d3c`.

---

## 12. Testing

```bash
cd backend && python -m pytest          # 12 tests
cd frontend && npm run build            # type-check (tsc) + production build
```

- `tests/test_api.py` tests the API and orchestration with stubbed agents: the happy path (including that the reference CSV reaches the validator), a normalizer failure skipping later steps, path-traversal protection, and validation of unknown customers.
- `tests/test_enrichment.py` tests the placeholder pass-through, and request building and response parsing for the Azure Function client (inline, blob, and unusable responses).
- The agents' own logic is tested in their own repos.

**Manual end-to-end check** (verified during development, with the LLM and AI off and placeholder enrichment):

| Input (from the normalizer repo's `test-data/`) | Profile | NEO rows | LAO rows | Validator |
|---|---|---|---|---|
| `05. Macmahon/WorkFile MacMahon - NEW2026.xlsx` | macmahon | 2,658 | 1,835 | 100% REJECTED (expected: not enriched) |
| `04. Thiess/New Westrac Thiess (WA) Supplier Plan_May 26_WORKFILE.xlsx` | thiess | 32 | 1,999 | 100% REJECTED (expected: not enriched) |

---

## 13. Deployment

The simplest option is the provided `Dockerfile`, which produces one container serving both the UI and the API. It can run on **Azure Container Apps** or **Azure App Service for Containers**:

1. Build and push: `docker build -t <acr>.azurecr.io/fleet-data-pipeline:latest . && docker push …`
2. Set the environment variables from §5 as app settings. Store the function key and API keys in Key Vault references.
3. Mount persistent storage at `/data` (for example an Azure Files share) so run history survives restarts.
4. For Entra ID auth to Foundry or Blob, give the app a **managed identity** with the Foundry User role and Storage Blob Data Contributor. `DefaultAzureCredential` picks it up.

**Before exposing it beyond a trusted network:**

- **Add authentication.** The API has none. Put it behind App Service / Container Apps authentication (Easy Auth with Entra ID) or an API gateway.
- **Single instance.** Run state is file-based and work runs on in-process threads, so do not scale out horizontally. To scale, move `RunStore` to a database and execution to a queue (for example Azure Storage Queue or Service Bus with a worker). The orchestrator only uses `store.get` and `store.update`.
- Upload size is not limited by the app. Set a limit at the proxy or ingress.

---

## 14. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| UI shows "Backend unreachable" | The backend is not running on :8000, or `VITE_API_PROXY` points to the wrong port. |
| Every row is `REJECTED` | Expected while `ENRICHMENT_MODE=mock` (§7.1). |
| Normalize fails with "no NEO or LAO output" | No sheet matched a role. Pick the right customer profile, or check `mapping_report.unmatched_roles` and `warnings` in the step detail. |
| A run shows "Interrupted by a server restart" | The server restarted mid-run. Runs are not resumed; start the run again. |
| Health shows the Mapper LLM as off | `USE_LLM=false`, or no key or endpoint for the selected `MODEL_PROVIDER`. |
| Health shows Validator AI as off | `PROJECT_ENDPOINT` / `MODEL_DEPLOYMENT_NAME` are not set, or `az login` is missing. The validator still runs deterministically. |
| `azure_function` mode fails immediately | `ENRICHMENT_FUNCTION_URL` is not set, or the function returned neither `EnrichedCsvBase64` nor `Container`+`EnrichedFile`. The error is shown on step 2. |
| `ModuleNotFoundError: mcp.server.fastmcp` | You are on mcp 2.x. The code already uses `mcp.server.mcpserver.MCPServer`; reinstall from `requirements.txt`. |
| pandas `UserWarning: Could not infer format` in logs | Comes from the normalizer's date profiling. Harmless. |

---

## 15. Known limitations and next steps

- **Connect the Snowflake Azure Function.** Confirm its contract and adjust the two wire-format methods (§7.3).
- **Validator reference data from Snowflake.** BR-26…28 currently need an uploaded reference CSV. The validator README (§10 there) describes a `ReferenceData.from_snowflake` extension point. The same Azure Function could serve that data.
- **Blob-storage mode in the UI.** With `STORAGE_BACKEND=azure_blob`, outputs go to Blob and the UI's file list and preview are empty. Add a Blob-backed file browser if that mode is needed.
- **Authentication, durable job queue and multi-instance scaling** (§13).
- **Per-run LLM toggle for the normalizer.** `USE_LLM` is process-wide because the agent reads it once at import.
