/**
 * Test-only regression fixture: one participant taking the same program in two cohorts. Built on top of the
 * shared synthetic dataset, which is never modified.
 */
import { syntheticAdapter } from '../../assessments/adapter';
import type { AssessmentDataset, AssessmentRecord, CohortKey } from '../../assessments/types';

const real = syntheticAdapter.getDataset();
const base = real.enrolments.find((e) => e.participantRef === 'P-1002' && e.programId === 'PRG-01')!;

export const SECOND_COHORT = 'B' as CohortKey;

const copies: AssessmentRecord[] = real.records
  .filter((r) => r.participantRef === 'P-1002' && r.programId === 'PRG-01')
  .map((r) => ({ ...r, id: `${r.id}-second`, cohort: SECOND_COHORT }));

export const twoCohorts: AssessmentDataset = {
  ...real,
  enrolments: [...real.enrolments, { ...base, cohort: SECOND_COHORT }],
  records: [...real.records, ...copies],
};
