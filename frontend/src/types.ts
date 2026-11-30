// Mirrors backend/app/models.py — keep in sync.

export type RunStatus = "queued" | "running" | "succeeded" | "failed";
export type StepStatus = "pending" | "running" | "succeeded" | "failed" | "skipped";
export type InputMode = "auto" | "single" | "workbooks" | "reference_files";
export type EnrichmentMode = "mock" | "azure_function";
export type Dataset = "NEO" | "LAO";

export interface Step {
  name: "normalize" | "enrich" | "validate";
  label: string;
  status: StepStatus;
  started_at: string | null;
  finished_at: string | null;
  detail: Record<string, any>;
  error: string | null;
}

export interface RunState {
  run_id: string;
  status: RunStatus;
  customer_id: string;
  customer_name: string | null;
  input_mode: InputMode;
  input_files: string[];
  reference_files: Partial<Record<Dataset, string>>;
  use_ai: boolean;
  enrichment_mode: EnrichmentMode;
  created_at: string;
  finished_at: string | null;
  datasets: Dataset[];
  steps: Step[];
  error: string | null;
}

export interface RunFile {
  path: string;
  size: number;
  category: "partial" | "enriched" | "validated" | "exceptions" | "other";
  dataset: Dataset | null;
}

export interface Customer {
  id: string;
  name: string;
}

export interface Health {
  status: string;
  enrichment: { mode: EnrichmentMode; function_configured: boolean };
  agents: {
    normalizer: { llm_configured: boolean; provider: string; storage_backend: string };
    validator: { ai_configured: boolean };
  };
}

export interface CsvPreview {
  path: string;
  columns: string[];
  rows: Record<string, string>[];
  total_rows: number;
  truncated: boolean;
}

// Shapes produced by the agents (stored verbatim in Step.detail)
export interface MappingRow {
  canonical_field: string;
  source_column: string | null;
  confidence: number;
  band: string;
  status: string;
  notes?: string;
}

export interface MappingReport {
  matched_sheets?: { role: string; sheet_name: string; rows: number }[];
  mappings?: Record<string, MappingRow[]>;
  column_confidence_summary?: Record<string, number>;
  row_counts?: Record<string, number>;
  warnings?: string[];
  llm_used?: boolean;
  prompt_variant?: string | null;
  exceptions_by_reason?: Record<string, Record<string, number>>;
}

export interface ValidationSummary {
  row_count: number;
  verdict_counts: Partial<Record<"AUTO_APPROVED" | "NEEDS_REVIEW" | "REJECTED", number>>;
  exception_count: number;
}
