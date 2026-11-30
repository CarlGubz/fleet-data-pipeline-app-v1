import { useEffect, useState } from "react";
import { api } from "../api";
import type { MappingReport, RunFile, RunState, Step, ValidationSummary } from "../types";
import CsvPreviewTable from "./CsvPreviewTable";
import StatusPill from "./StatusPill";

interface Props {
  runId: string;
  onChange: () => void;
}

const isActive = (r: RunState | null) => !!r && (r.status === "queued" || r.status === "running");

export default function RunDetail({ runId, onChange }: Props) {
  const [run, setRun] = useState<RunState | null>(null);
  const [files, setFiles] = useState<RunFile[]>([]);
  const [preview, setPreview] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Poll the run while it's in flight; load its files once it settles.
  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setRun(null);
    setFiles([]);
    setPreview(null);
    setError(null);

    const tick = async () => {
      try {
        const r = await api.run(runId);
        if (cancelled) return;
        setRun(r);
        if (isActive(r)) {
          timer = setTimeout(tick, 1500);
        } else {
          setFiles(await api.files(runId));
          onChange();
        }
      } catch (e) {
        if (!cancelled) setError((e as Error).message);
      }
    };
    tick();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId]);

  if (error) return <div className="banner error">{error}</div>;
  if (!run) return <div className="card">Loading…</div>;

  const step = (name: Step["name"]) => run.steps.find((s) => s.name === name)!;

  return (
    <div className="detail">
      <div className="card">
        <div className="detail-head">
          <div>
            <h2>{run.customer_name || step("normalize").detail.customer_name || run.customer_id}</h2>
            <div className="muted small mono">{run.run_id}</div>
          </div>
          <StatusPill status={run.status} />
        </div>
        <dl className="meta">
          <dt>Input</dt>
          <dd>{run.input_files.join(", ")}</dd>
          <dt>Profile</dt>
          <dd>{run.customer_id}</dd>
          <dt>Mode</dt>
          <dd>{step("normalize").detail.input_mode ?? run.input_mode}</dd>
          <dt>Validator AI</dt>
          <dd>{run.use_ai ? "requested" : "off"}</dd>
          <dt>Started</dt>
          <dd>{new Date(run.created_at).toLocaleString()}</dd>
        </dl>
        {run.error && <div className="banner error">{run.error}</div>}
        <Timeline steps={run.steps} />
      </div>

      <NormalizePanel step={step("normalize")} />
      <EnrichPanel step={step("enrich")} />
      <ValidatePanel step={step("validate")} />

      {files.length > 0 && (
        <div className="card">
          <h3>Output files</h3>
          <div className="table-scroll">
            <table className="files">
              <thead>
                <tr>
                  <th>File</th>
                  <th>Stage</th>
                  <th>Dataset</th>
                  <th className="num">Size</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {files.map((f) => (
                  <tr key={f.path} className={preview === f.path ? "selected" : undefined}>
                    <td className="mono ellipsis" title={f.path}>
                      {f.path}
                    </td>
                    <td>
                      <span className={`tag tag-${f.category}`}>{f.category}</span>
                    </td>
                    <td>{f.dataset ?? "—"}</td>
                    <td className="num">{formatBytes(f.size)}</td>
                    <td className="actions">
                      <button onClick={() => setPreview(f.path)}>Preview</button>
                      <a className="button" href={api.downloadUrl(run.run_id, f.path)} download>
                        Download
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {preview && <CsvPreviewTable runId={run.run_id} path={preview} onClose={() => setPreview(null)} />}
    </div>
  );
}

function Timeline({ steps }: { steps: Step[] }) {
  return (
    <ol className="timeline">
      {steps.map((s, i) => (
        <li key={s.name} className={`tl-${s.status}`}>
          <span className="tl-num">{i + 1}</span>
          <div>
            <div className="tl-label">{s.label}</div>
            <div className="small muted">
              <StatusPill status={s.status} /> {duration(s)}
            </div>
            {s.error && <div className="small error-text">{s.error}</div>}
          </div>
        </li>
      ))}
    </ol>
  );
}

function NormalizePanel({ step }: { step: Step }) {
  const report = step.detail.mapping_report as MappingReport | undefined;
  if (!report) return null;
  const counts = report.row_counts ?? {};
  const conf = report.column_confidence_summary ?? {};
  return (
    <div className="card">
      <h3>1 · Normalize &amp; map</h3>
      <div className="kv-grid">
        <KV k="Prompt variant" v={report.prompt_variant ?? "—"} />
        <KV k="LLM used" v={report.llm_used ? "yes" : "no (deterministic)"} />
        <KV k="Sheets matched" v={(report.matched_sheets ?? []).map((s) => `${s.sheet_name} → ${s.role}`).join(", ") || "—"} />
      </div>
      <div className="stats">
        {["NEO", "LAO"].filter((ds) => ds in counts).map((ds) => (
          <div className="stat" key={ds}>
            <div className="stat-label">{ds} rows</div>
            <div className="stat-value">{counts[ds].toLocaleString()}</div>
            <div className="small muted">
              {counts[`${ds}_Exceptions`] ?? 0} exceptions · {counts[`${ds}_DuplicateDates`] ?? 0} duplicates ·{" "}
              {counts[`${ds}_ExcludedComponents`] ?? 0} excluded
            </div>
            {conf[`${ds}_mean`] !== undefined && (
              <div className="small muted">
                column conf. {pct(conf[`${ds}_mean`])} · row conf. {pct(conf[`${ds}_row_confidence_mean`])}
              </div>
            )}
          </div>
        ))}
      </div>
      {!!report.warnings?.length && (
        <div className="banner warn">
          <strong>Warnings</strong>
          <ul>
            {report.warnings.map((w, i) => (
              <li key={i}>{w}</li>
            ))}
          </ul>
        </div>
      )}
      {report.mappings &&
        Object.entries(report.mappings).map(([ds, rows]) => (
          <details key={ds} className="mapping">
            <summary>
              {ds} column mappings ({rows.filter((r) => r.source_column).length}/{rows.length} mapped)
            </summary>
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Target field</th>
                    <th>Source column</th>
                    <th className="num">Confidence</th>
                    <th>Band</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.canonical_field}>
                      <td>{r.canonical_field}</td>
                      <td>{r.source_column ?? <span className="muted">—</span>}</td>
                      <td className="num">{pct(r.confidence)}</td>
                      <td>
                        <span className={`tag band-${r.band}`}>{r.band}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        ))}
    </div>
  );
}

function EnrichPanel({ step }: { step: Step }) {
  const entries = Object.entries(step.detail) as [string, any][];
  if (!entries.length) return null;
  return (
    <div className="card">
      <h3>2 · Enrich from AMT Snowflake</h3>
      {entries.some(([, d]) => d.placeholder) && (
        <div className="banner warn">
          Placeholder enrichment: the Azure Function is not connected yet, so the normalized data was passed through
          unchanged. Expect the validator to reject rows whose enrichment fields are blank.
        </div>
      )}
      <div className="stats">
        {entries.map(([ds, d]) => (
          <div className="stat" key={ds}>
            <div className="stat-label">
              {ds} · {d.mode}
            </div>
            <div className="small">
              CSV rows {d.handoff?.CsvRows ?? "—"} · Snowflake rows {d.handoff?.SnowflakeRows ?? "—"} · matched{" "}
              {d.handoff?.MatchedRows ?? "—"}
            </div>
            <div className="small muted mono">{d.enriched_file ?? `${d.handoff?.Container}/${d.handoff?.EnrichedFile}`}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

const VERDICTS = ["AUTO_APPROVED", "NEEDS_REVIEW", "REJECTED"] as const;

function ValidatePanel({ step }: { step: Step }) {
  const entries = Object.entries(step.detail) as [string, any][];
  if (!entries.length) return null;
  return (
    <div className="card">
      <h3>3 · Validate</h3>
      <div className="stats">
        {entries.map(([ds, d]) => {
          if (d.status !== "succeeded") {
            return (
              <div className="stat" key={ds}>
                <div className="stat-label">{ds}</div>
                <div className="error-text small">{d.error}</div>
              </div>
            );
          }
          const s = d.summary as ValidationSummary;
          const total = s.row_count || 1;
          return (
            <div className="stat wide" key={ds}>
              <div className="stat-label">
                {ds} · {s.row_count.toLocaleString()} rows {d.reference_used ? "· with AMT reference" : ""}
              </div>
              <div className="verdict-bar" role="img" aria-label="verdict distribution">
                {VERDICTS.map((v) =>
                  s.verdict_counts[v] ? (
                    <span key={v} className={`seg verdict-bg-${v}`} style={{ width: `${(100 * s.verdict_counts[v]!) / total}%` }} />
                  ) : null,
                )}
              </div>
              <div className="legend small">
                {VERDICTS.map((v) => (
                  <span key={v}>
                    <i className={`swatch verdict-bg-${v}`} />
                    {v.replace("_", " ").toLowerCase()}: {(s.verdict_counts[v] ?? 0).toLocaleString()}
                  </span>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function KV({ k, v }: { k: string; v: string }) {
  return (
    <div>
      <div className="small muted">{k}</div>
      <div>{v}</div>
    </div>
  );
}

function pct(n: number | undefined) {
  return n === undefined || n === null ? "—" : `${Math.round(n * 100)}%`;
}

function formatBytes(n: number) {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function duration(s: Step) {
  if (!s.started_at) return "";
  const end = s.finished_at ? new Date(s.finished_at) : new Date();
  const sec = Math.max(0, Math.round((end.getTime() - new Date(s.started_at).getTime()) / 1000));
  return `${sec}s`;
}
