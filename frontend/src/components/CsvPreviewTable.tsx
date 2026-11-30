import { useEffect, useState } from "react";
import { api } from "../api";
import type { CsvPreview } from "../types";

interface Props {
  runId: string;
  path: string;
  onClose: () => void;
}

// Columns the agents append — shown first so the interesting part is visible without scrolling.
const PRIORITY = [
  "ValidationVerdict",
  "PosteriorConfidenceScore",
  "ExceptionFields",
  "ExceptionReason",
  "AssetName",
  "ComponentCode",
  "ModifierCode",
  "AMTKey",
  "ConfidenceScore",
];

export default function CsvPreviewTable({ runId, path, onClose }: Props) {
  const [data, setData] = useState<CsvPreview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setData(null);
    setError(null);
    api.preview(runId, path, 100).then(setData).catch((e: Error) => setError(e.message));
  }, [runId, path]);

  const columns = data
    ? [...PRIORITY.filter((c) => data.columns.includes(c)), ...data.columns.filter((c) => !PRIORITY.includes(c))]
    : [];

  return (
    <div className="card preview">
      <div className="preview-head">
        <h3 className="mono ellipsis">{path}</h3>
        <button onClick={onClose} aria-label="Close preview">
          ✕
        </button>
      </div>
      {error && <div className="banner error">{error}</div>}
      {!data && !error && <p className="muted">Loading…</p>}
      {data && (
        <>
          <p className="muted small">
            {data.truncated ? `First ${data.rows.length} of ${data.total_rows.toLocaleString()} rows` : `${data.total_rows} rows`}
          </p>
          {data.rows.length === 0 ? (
            <p className="muted">Empty file.</p>
          ) : (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    {columns.map((c) => (
                      <th key={c}>{c}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((row, i) => (
                    <tr key={i}>
                      {columns.map((c) => (
                        <td key={c} className={c === "ValidationVerdict" ? `verdict-${row[c]}` : undefined} title={row[c]}>
                          {row[c]}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </div>
  );
}
