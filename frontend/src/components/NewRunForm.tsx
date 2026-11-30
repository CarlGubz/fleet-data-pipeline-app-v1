import { useState, type FormEvent } from "react";
import { api } from "../api";
import type { Customer, EnrichmentMode, InputMode, RunState } from "../types";

interface Props {
  customers: Customer[];
  defaultEnrichment: EnrichmentMode;
  onCreated: (run: RunState) => void;
}

const MODES: { value: InputMode; label: string; hint: string }[] = [
  { value: "auto", label: "Auto-detect", hint: "1 file → single; several Excel → merge; several CSV → reference files" },
  { value: "single", label: "Single workbook / CSV", hint: "One customer file" },
  { value: "workbooks", label: "Merge workbooks", hint: "Several Excel workbooks unioned into ONE NEO/LAO" },
  { value: "reference_files", label: "Reference CSVs", hint: "Standalone CSVs (LTP, Measurement Points…), role per file" },
];

export default function NewRunForm({ customers, defaultEnrichment, onCreated }: Props) {
  const [files, setFiles] = useState<File[]>([]);
  const [customerId, setCustomerId] = useState("default");
  const [customerName, setCustomerName] = useState("");
  const [mode, setMode] = useState<InputMode>("auto");
  const [useAi, setUseAi] = useState(false);
  const [enrichment, setEnrichment] = useState<EnrichmentMode | "">("");
  const [refNeo, setRefNeo] = useState<File | null>(null);
  const [refLao, setRefLao] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [formKey, setFormKey] = useState(0); // remount file inputs to clear them

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!files.length) return setError("Choose at least one input file.");
    const form = new FormData();
    files.forEach((f) => form.append("files", f));
    form.append("customer_id", customerId);
    if (customerName.trim()) form.append("customer_name", customerName.trim());
    form.append("input_mode", mode);
    form.append("use_ai", String(useAi));
    if (enrichment) form.append("enrichment_mode", enrichment);
    if (refNeo) form.append("reference_neo", refNeo);
    if (refLao) form.append("reference_lao", refLao);

    setBusy(true);
    setError(null);
    try {
      onCreated(await api.createRun(form));
      setFiles([]);
      setRefNeo(null);
      setRefLao(null);
      setFormKey((k) => k + 1);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card form" onSubmit={submit} key={formKey}>
      <h2>New run</h2>

      <label className="field">
        <span>Customer file(s)</span>
        <input
          type="file"
          multiple
          accept=".xlsx,.xls,.xlsm,.xlsb,.csv"
          onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
        />
        {files.length > 1 && <small className="muted">{files.length} files selected</small>}
      </label>

      <div className="row2">
        <label className="field">
          <span>Customer profile</span>
          <select value={customerId} onChange={(e) => setCustomerId(e.target.value)}>
            {(customers.length ? customers : [{ id: "default", name: "default" }]).map((c) => (
              <option key={c.id} value={c.id}>
                {c.id === "default" ? "default (auto-detect)" : c.name}
              </option>
            ))}
          </select>
        </label>
        <label className="field">
          <span>Display name (optional)</span>
          <input value={customerName} onChange={(e) => setCustomerName(e.target.value)} placeholder="e.g. FMG" />
        </label>
      </div>

      <label className="field">
        <span>Input mode</span>
        <select value={mode} onChange={(e) => setMode(e.target.value as InputMode)}>
          {MODES.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>
        <small className="muted">{MODES.find((m) => m.value === mode)?.hint}</small>
      </label>

      <details className="advanced">
        <summary>Validation &amp; enrichment options</summary>
        <label className="check">
          <input type="checkbox" checked={useAi} onChange={(e) => setUseAi(e.target.checked)} />
          Use validator AI reasoning layer (needs Foundry config)
        </label>
        <label className="field">
          <span>Snowflake enrichment</span>
          <select value={enrichment} onChange={(e) => setEnrichment(e.target.value as EnrichmentMode | "")}>
            <option value="">Server default ({defaultEnrichment})</option>
            <option value="mock">Placeholder (pass-through)</option>
            <option value="azure_function">Azure Function</option>
          </select>
        </label>
        <label className="field">
          <span>AMT reference CSV — NEO (optional)</span>
          <input type="file" accept=".csv" onChange={(e) => setRefNeo(e.target.files?.[0] ?? null)} />
        </label>
        <label className="field">
          <span>AMT reference CSV — LAO (optional)</span>
          <input type="file" accept=".csv" onChange={(e) => setRefLao(e.target.files?.[0] ?? null)} />
        </label>
      </details>

      {error && <div className="banner error">{error}</div>}
      <button className="primary" type="submit" disabled={busy || !files.length}>
        {busy ? "Uploading…" : "Run pipeline"}
      </button>
    </form>
  );
}
