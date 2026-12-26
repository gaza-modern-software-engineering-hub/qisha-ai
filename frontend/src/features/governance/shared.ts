/**
 * The only place where Governance reaches into another feature's UI. Everything else imports from here, so a later
 * move to `components/ui` touches one file. Governance reads the assessments dataset only to derive counts.
 */
export { tstyles } from '../analytics/ui';
export { Hero, StateBox } from '../training/ui';
export { useCenterActive } from '../assessments/ui';
export type { AssessmentDataset } from '../assessments/types';
