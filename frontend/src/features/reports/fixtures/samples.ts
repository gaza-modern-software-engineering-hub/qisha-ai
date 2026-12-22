import type { SampleEntry } from '../types';

/**
 * ILLUSTRATIVE sample entries. Invented to show the overview layout: they are not generated documents, and their
 * statuses and periods are not real report records.
 */
export const SAMPLES: SampleEntry[] = [
  { id: 'S-01', type: 'training', programId: 'PRG-01', cohort: 'all', period: 'h2', status: 'pt' },
  { id: 'S-02', type: 'cohort', programId: 'PRG-02', cohort: 'all', period: 'h2', status: 'rv' },
  { id: 'S-03', type: 'compare', programId: 'PRG-03', cohort: 'all', period: 'all', status: 'rv' },
  { id: 'S-04', type: 'skillgap', programId: 'PRG-05', cohort: 'all', period: 'h1', status: 'rv' },
  { id: 'S-05', type: 'progress', programId: 'PRG-02', cohort: 'D', period: 'h2', status: 'dr' },
  { id: 'S-06', type: 'institution', programId: 'all', cohort: 'all', period: 'all', status: 'pt' },
  { id: 'S-07', type: 'training', programId: 'PRG-04', cohort: 'all', period: 'all', status: 'pt' },
  { id: 'S-08', type: 'ai', programId: 'all', cohort: 'all', period: 'all', status: 'ua' },
];
