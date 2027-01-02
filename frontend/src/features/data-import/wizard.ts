import type {
  ColumnFilter,
  FilterState,
  ImportDataset,
  MappingValue,
  PreviewState,
  SeverityFilter,
  SimulatedFinding,
  StepId,
  ValidationCounts,
  WizardState,
} from './types';
import { LAST_STEP } from './types';

/* ---------------- selectors (single sources of truth, shared by every step) ---------------- */

export const suggestedMapping = (data: ImportDataset): MappingValue[] =>
  data.columns.map((c) => c.suggestion ?? '');
export const mappedCount = (mapping: readonly MappingValue[]): number => mapping.filter(Boolean).length;

/** Simulated validation counts. 'clean' is a preview condition that shows zero findings. Never derived from missing data. */
export function validationCounts(data: ImportDataset, preview: PreviewState = 'ready'): ValidationCounts {
  const total = data.file.rows;
  if (preview === 'clean') return { valid: total, warnings: 0, errors: 0, total };
  const errors = data.findings.filter((f) => f.severity === 'error').length;
  const warnings = data.findings.length - errors;
  return { valid: total - errors - warnings, warnings, errors, total };
}

export function filterFindings(findings: readonly SimulatedFinding[], f: FilterState): SimulatedFinding[] {
  return findings
    .filter(
      (x) =>
        (f.severity === 'all' || x.severity === f.severity) &&
        (f.column === 'all' || x.columnIndex === f.column),
    )
    .sort((a, b) => a.row - b.row);
}

/** Exact percentage, one decimal at most (197/200 → 98.5, 200/200 → 100). */
export function completionPercent(completed: number, total: number): number {
  return total === 0 ? 0 : Number(((completed / total) * 100).toFixed(1));
}

export interface ProcessingResult {
  rowsRead: number;
  completed: number;
  failed: number;
  percent: number;
}
export function processingResult(data: ImportDataset, retry: WizardState['retry']): ProcessingResult {
  const p = data.processing;
  const completed = retry === 'done' ? p.afterRetryCompleted : p.completed;
  return {
    rowsRead: p.rowsRead,
    completed,
    failed: p.rowsRead - completed,
    percent: completionPercent(completed, p.rowsRead),
  };
}

/** Why "Continue" is unavailable (an i18n key under dataImport.*), or '' when it is available. */
export function continueBlockedReason(state: WizardState, preview: PreviewState): string {
  const { step } = state;
  if (step === 1) {
    if (preview === 'failure') return 'w_fail';
    if (preview === 'loading') return 'w_loading';
    if (state.upload.status === 'none') return 'w_nofile';
    if (state.upload.status === 'uploading') return 'w_up';
    return '';
  }
  if (preview === 'loading') return 'w_loading';
  if (preview === 'failure') return 'w_fail';
  if (preview === 'empty' && step <= 4) return 'w_empty';
  return '';
}

export const canJumpTo = (state: WizardState, i: StepId): boolean =>
  i <= state.maxStep && i !== state.step && state.run.status === 'idle' && i < LAST_STEP;

/* ---------------- state machine ---------------- */

export type WizardAction =
  | { type: 'SELECT_FILE'; data: ImportDataset }
  | { type: 'UPLOAD_TICK' }
  | { type: 'UPLOAD_COMPLETE' }
  | { type: 'REMOVE_FILE'; data: ImportDataset }
  | { type: 'GO'; step: StepId }
  | { type: 'NEXT' }
  | { type: 'BACK' }
  | { type: 'SET_MAPPING'; column: number; value: MappingValue }
  | { type: 'RESET_SUGGESTIONS'; data: ImportDataset }
  | { type: 'CLEAR_MAPPING'; columns: number }
  | { type: 'SET_SEVERITY'; severity: SeverityFilter }
  | { type: 'SET_COLUMN'; column: ColumnFilter }
  | { type: 'RESET_FILTERS' }
  | { type: 'SET_AGREE'; agree: boolean }
  | { type: 'ASK_CANCEL' }
  | { type: 'KEEP_EDITING' }
  | { type: 'START_RUN' }
  | { type: 'RUN_TICK' }
  | { type: 'RUN_COMPLETE' }
  | { type: 'RETRY_START' }
  | { type: 'RETRY_DONE' }
  | { type: 'RESET'; data: ImportDataset };

export const DEFAULT_FILTER: FilterState = { severity: 'all', column: 'all' };

export function initialWizardState(data: ImportDataset): WizardState {
  return {
    step: 1,
    maxStep: 1,
    upload: { status: 'none', progress: 0 },
    mapping: suggestedMapping(data),
    touched: data.columns.map(() => false),
    filter: DEFAULT_FILTER,
    agree: false,
    cancelAsk: false,
    run: { status: 'idle', percent: 0 },
    retry: 'idle',
  };
}

/** Illustrative upload tick: +9 / +5 / +3 per tick (about 1.9s in total at 110ms). */
export const uploadIncrement = (progress: number): number => (progress < 70 ? 9 : progress < 90 ? 5 : 3);
export const RUN_INCREMENT = 4;

/**
 * Downstream results (validation view, review, confirmation) depend on the mapping, so a mapping change
 * invalidates them: the user must pass through validation and review again.
 */
function invalidateAfterMapping(s: WizardState): WizardState {
  return {
    ...s,
    agree: false,
    filter: DEFAULT_FILTER,
    cancelAsk: false,
    maxStep: Math.min(s.maxStep, 3) as StepId,
  };
}

export function wizardReducer(state: WizardState, action: WizardAction): WizardState {
  switch (action.type) {
    case 'SELECT_FILE':
      // A new (sample) file invalidates everything that was derived from the previous one.
      return { ...initialWizardState(action.data), upload: { status: 'uploading', progress: 0 } };
    case 'UPLOAD_TICK': {
      if (state.upload.status !== 'uploading') return state;
      const progress = Math.min(100, state.upload.progress + uploadIncrement(state.upload.progress));
      return {
        ...state,
        upload: progress >= 100 ? { status: 'ready', progress: 100 } : { status: 'uploading', progress },
      };
    }
    case 'UPLOAD_COMPLETE':
      return state.upload.status === 'none'
        ? state
        : { ...state, upload: { status: 'ready', progress: 100 } };
    case 'REMOVE_FILE':
      return initialWizardState(action.data);
    case 'GO': {
      if (action.step < 1 || action.step > LAST_STEP) return state;
      return {
        ...state,
        step: action.step,
        maxStep: Math.max(state.maxStep, action.step) as StepId,
        cancelAsk: false,
      };
    }
    case 'NEXT':
      return wizardReducer(state, { type: 'GO', step: Math.min(LAST_STEP, state.step + 1) as StepId });
    case 'BACK':
      return wizardReducer(state, { type: 'GO', step: Math.max(1, state.step - 1) as StepId });
    case 'SET_MAPPING': {
      const mapping = state.mapping.slice();
      mapping[action.column] = action.value;
      const touched = state.touched.slice();
      touched[action.column] = true;
      return invalidateAfterMapping({ ...state, mapping, touched });
    }
    case 'RESET_SUGGESTIONS':
      return invalidateAfterMapping({
        ...state,
        mapping: suggestedMapping(action.data),
        touched: action.data.columns.map(() => false),
      });
    case 'CLEAR_MAPPING':
      return invalidateAfterMapping({
        ...state,
        mapping: Array.from({ length: action.columns }, () => '' as MappingValue),
        touched: Array.from({ length: action.columns }, () => true),
      });
    case 'SET_SEVERITY':
      return { ...state, filter: { ...state.filter, severity: action.severity } };
    case 'SET_COLUMN':
      return { ...state, filter: { ...state.filter, column: action.column } };
    case 'RESET_FILTERS':
      return { ...state, filter: DEFAULT_FILTER };
    case 'SET_AGREE':
      return { ...state, agree: action.agree };
    case 'ASK_CANCEL':
      return { ...state, cancelAsk: true };
    case 'KEEP_EDITING':
      return { ...state, cancelAsk: false };
    case 'START_RUN':
      // Explicit confirmation is required; the wizard never starts a run without it.
      if (!state.agree || state.run.status !== 'idle') return state;
      return {
        ...state,
        step: LAST_STEP,
        maxStep: LAST_STEP,
        cancelAsk: false,
        run: { status: 'running', percent: 0 },
        retry: 'idle',
      };
    case 'RUN_TICK': {
      if (state.run.status !== 'running') return state;
      const percent = Math.min(100, state.run.percent + RUN_INCREMENT);
      return { ...state, run: { status: percent >= 100 ? 'done' : 'running', percent } };
    }
    case 'RUN_COMPLETE':
      return state.run.status === 'running' ? { ...state, run: { status: 'done', percent: 100 } } : state;
    case 'RETRY_START':
      return state.run.status === 'done' && state.retry === 'idle' ? { ...state, retry: 'running' } : state;
    case 'RETRY_DONE':
      return state.retry === 'running' ? { ...state, retry: 'done' } : state;
    case 'RESET':
      return initialWizardState(action.data);
  }
}
