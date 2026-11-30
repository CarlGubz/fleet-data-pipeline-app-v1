import type { RunState } from "../types";
import StatusPill from "./StatusPill";

interface Props {
  runs: RunState[];
  selected: string | null;
  onSelect: (id: string) => void;
}

export default function RunList({ runs, selected, onSelect }: Props) {
  return (
    <div className="card">
      <h2>History</h2>
      {runs.length === 0 && <p className="muted">No runs yet.</p>}
      <ul className="runlist">
        {runs.map((r) => (
          <li key={r.run_id}>
            <button className={r.run_id === selected ? "active" : ""} onClick={() => onSelect(r.run_id)}>
              <div className="runlist-top">
                <strong>{r.customer_name || r.customer_id}</strong>
                <StatusPill status={r.status} />
              </div>
              <div className="muted small mono">{r.run_id}</div>
              <div className="muted small ellipsis">{r.input_files.join(", ")}</div>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
