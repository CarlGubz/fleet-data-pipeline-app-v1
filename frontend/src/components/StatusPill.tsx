import type { RunStatus, StepStatus } from "../types";

export default function StatusPill({ status }: { status: RunStatus | StepStatus }) {
  return <span className={`pill pill-${status}`}>{status}</span>;
}
