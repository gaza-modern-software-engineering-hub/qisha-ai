/**
 * The only place where Reports reaches into another feature's UI, CSS, metrics or names helper.
 * Everything else imports from here, so a later move to `components/ui` touches one file.
 * Metric functions are the SAME ones Advanced Analytics uses, so the two modules cannot disagree.
 */
export {
  DEFAULT_REFERENCE,
  MIN_PAIRS,
  NO_FILTERS,
  REFERENCE_RANGE,
  SAMPLE_TODAY,
  aggregate,
  byCohort,
  byProgram,
  fmt1,
  round1,
  scope,
  signed1,
  type Aggregate,
  type DatePreset,
  type Filters,
  type ScopedEnrolment,
} from '../analytics/metrics';
export {
  ChartCard,
  ColumnChart,
  DataTable,
  HRow,
  LegendPP,
  Seg,
  Source,
  cssVars,
  show,
  type ColumnGroup,
} from '../analytics/ui';
export { styles as an, tstyles } from '../analytics/ui';
export { Hero, StateBox, tipAttr, useTooltip } from '../training/ui';
export { useCenterActive, useNames } from '../assessments/ui';
export { fmt } from '../assessments/model';
