/**
 * Typed view models for the Smart Data Import wizard.
 * Everything here is a frontend simulation model: NOT a data schema, validation rule set or API contract.
 */

export type StepId = 1 | 2 | 3 | 4 | 5 | 6;
export const STEP_IDS: readonly StepId[] = [1, 2, 3, 4, 5, 6];
export const LAST_STEP: StepId = 6;

/** Illustrative destination fields. "Required" is intentionally undefined. */
export type DestinationId = 'ref' | 'cohort' | 'program' | 'type' | 'score' | 'date' | 'note';
export type MappingValue = DestinationId | '';

export type Severity = 'error' | 'warning';
export type SeverityFilter = 'all' | Severity;
export type ColumnFilter = 'all' | number;

/** Preview-only simulated data conditions, supplied by the host (development preview), never by the wizard itself. */
export type PreviewState = 'ready' | 'loading' | 'empty' | 'clean' | 'failure';

export type FindingMessageId =
  | 'nonNumber'
  | 'missingScore'
  | 'invalidDate'
  | 'emptyCell'
  | 'unknownLabel'
  | 'dateFormat'
  | 'extraSpace'
  | 'letterCase'
  | 'lineBreak';

export interface SourceColumn {
  letter: string;
  /** Header text as it appears in the (synthetic) file. */
  name: string;
  samples: string[];
  /** Static illustrative default, not an AI or matching result. */
  suggestion: DestinationId | null;
}

export interface SimulatedFinding {
  row: number;
  /** Index into `columns`. */
  columnIndex: number;
  severity: Severity;
  messageId: FindingMessageId;
  /** Value shown from the file; null = the cell is empty. */
  found: string | null;
  /** Preview-only suggestion; null = "needs the source value". */
  suggested: string | null;
}

export interface ImportDataset {
  file: { name: string; type: string; displayedSize: string; rows: number; columns: number };
  destinations: DestinationId[];
  columns: SourceColumn[];
  previewRows: string[][];
  findings: SimulatedFinding[];
  /** Simulated processing outcome. This is NOT a validation result and not an approved import policy. */
  processing: {
    rowsRead: number;
    completed: number;
    failed: number;
    failedRows: number[];
    afterRetryCompleted: number;
  };
}

export interface ValidationCounts {
  valid: number;
  warnings: number;
  errors: number;
  total: number;
}

export interface UploadState {
  status: 'none' | 'uploading' | 'ready';
  /** 0–100, illustrative. */
  progress: number;
}

export interface FilterState {
  severity: SeverityFilter;
  column: ColumnFilter;
}

export type RunStatus = 'idle' | 'running' | 'done';
export type RetryStatus = 'idle' | 'running' | 'done';

export interface WizardState {
  step: StepId;
  /** Highest step the user may jump back/forward to via the stepper. */
  maxStep: StepId;
  upload: UploadState;
  mapping: MappingValue[];
  /** True once the user has changed that column's mapping (hides the "Suggested" chip). */
  touched: boolean[];
  filter: FilterState;
  agree: boolean;
  cancelAsk: boolean;
  run: { status: RunStatus; percent: number };
  retry: RetryStatus;
}
