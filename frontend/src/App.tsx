import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import type { Customer, Health, RunState } from "./types";
import NewRunForm from "./components/NewRunForm";
import RunList from "./components/RunList";
import RunDetail from "./components/RunDetail";

export default function App() {
  const [health, setHealth] = useState<Health | null>(null);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [runs, setRuns] = useState<RunState[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refreshRuns = useCallback(async () => {
    try {
      setRuns(await api.runs());
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    Promise.all([api.health(), api.customers()])
      .then(([h, c]) => {
        setHealth(h);
        setCustomers(c);
      })
      .catch((e: Error) => setError(`Backend unreachable: ${e.message}`));
    refreshRuns();
  }, [refreshRuns]);

  // Keep the history list fresh while anything is still in flight.
  const anyActive = runs.some((r) => r.status === "queued" || r.status === "running");
  useEffect(() => {
    if (!anyActive) return;
    const t = setInterval(refreshRuns, 3000);
    return () => clearInterval(t);
  }, [anyActive, refreshRuns]);

  return (
    <div className="app">
      <header className="topbar">
        <div>
          <h1>Fleet Data Pipeline</h1>
          <p className="muted">Normalize → Enrich (AMT Snowflake) → Validate</p>
        </div>
        {health && (
          <div className="badges">
            <Badge ok={health.agents.normalizer.llm_configured} label={`Mapper LLM (${health.agents.normalizer.provider})`} />
            <Badge ok={health.agents.validator.ai_configured} label="Validator AI" />
            <Badge
              ok={health.enrichment.mode === "azure_function" && health.enrichment.function_configured}
              warn={health.enrichment.mode === "mock"}
              label={health.enrichment.mode === "mock" ? "Snowflake enrichment: placeholder" : "Snowflake enrichment: Azure Function"}
            />
          </div>
        )}
      </header>

      {error && (
        <div className="banner error" onClick={() => setError(null)}>
          {error}
        </div>
      )}

      <main className="layout">
        <aside className="sidebar">
          <NewRunForm
            customers={customers}
            defaultEnrichment={health?.enrichment.mode ?? "mock"}
            onCreated={(run) => {
              setRuns((prev) => [run, ...prev]);
              setSelected(run.run_id);
            }}
          />
          <RunList runs={runs} selected={selected} onSelect={setSelected} />
        </aside>
        <section className="content">
          {selected ? (
            <RunDetail runId={selected} onChange={refreshRuns} />
          ) : (
            <div className="card empty">
              <h2>No run selected</h2>
              <p className="muted">Upload a customer workbook to start a run, or pick one from the history.</p>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

function Badge({ ok, warn, label }: { ok: boolean; warn?: boolean; label: string }) {
  const cls = ok ? "ok" : warn ? "warn" : "off";
  return (
    <span className={`badge ${cls}`} title={ok ? "configured" : "not configured"}>
      <span className="dot" />
      {label}
    </span>
  );
}
