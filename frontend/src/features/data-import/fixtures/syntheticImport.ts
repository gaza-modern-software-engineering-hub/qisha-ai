import type { FindingMessageId, ImportDataset, SimulatedFinding } from '../types';

/**
 * SYNTHETIC fixtures for the Smart Data Import design (from the approved handoff `synthetic-import.json`).
 * Illustrative only: not a schema, not validation rules, not an API contract. No file is read.
 */

type F = [
  row: number,
  col: number,
  severity: 'error' | 'warning',
  id: FindingMessageId,
  found: string | null,
  fix: string | null,
];

// [row, column index, severity, message, found, suggested]
const FINDINGS: F[] = [
  [8, 5, 'warning', 'dateFormat', '04-03-2026', '2026-03-04'],
  [14, 4, 'error', 'nonNumber', '6l', '61'],
  [19, 5, 'warning', 'dateFormat', '12-03-2026', '2026-03-12'],
  [21, 1, 'warning', 'extraSpace', 'Cohort B␣', 'Cohort B'],
  [29, 4, 'error', 'missingScore', 'n/a', null],
  [37, 5, 'error', 'invalidDate', '31/02/2026', '2026-02-28'],
  [44, 5, 'warning', 'dateFormat', '21-03-2026', '2026-03-21'],
  [52, 0, 'error', 'emptyCell', null, 'P-1052'],
  [57, 1, 'warning', 'extraSpace', '␣Cohort D', 'Cohort D'],
  [63, 5, 'warning', 'dateFormat', '02-04-2026', '2026-04-02'],
  [88, 3, 'error', 'unknownLabel', 'Mid', 'Post'],
  [90, 2, 'warning', 'letterCase', 'program a', 'Program A'],
  [102, 2, 'warning', 'letterCase', 'PROGRAM B', 'Program B'],
  [120, 6, 'warning', 'lineBreak', 'Needs ↵ follow-up', 'Needs follow-up'],
  [133, 6, 'warning', 'lineBreak', 'Late ↵ arrival', 'Late arrival'],
  [141, 1, 'error', 'emptyCell', null, 'Cohort C'],
  [150, 3, 'warning', 'letterCase', 'post', 'Post'],
  [171, 3, 'warning', 'letterCase', 'PRE', 'Pre'],
];

const findings: SimulatedFinding[] = FINDINGS.map(
  ([row, columnIndex, severity, messageId, found, suggested]) => ({
    row,
    columnIndex,
    severity,
    messageId,
    found,
    suggested,
  }),
);

export const syntheticImport: ImportDataset = {
  file: { name: 'assessments_sample.csv', type: 'CSV', displayedSize: '48.6 KB', rows: 200, columns: 8 },
  destinations: ['ref', 'cohort', 'program', 'type', 'score', 'date', 'note'],
  columns: [
    { letter: 'A', name: 'Participant Ref', samples: ['P-1001', 'P-1002', 'P-1003'], suggestion: 'ref' },
    { letter: 'B', name: 'Cohort', samples: ['Cohort A', 'Cohort A', 'Cohort A'], suggestion: 'cohort' },
    { letter: 'C', name: 'Program', samples: ['Program A', 'Program A', 'Program A'], suggestion: 'program' },
    { letter: 'D', name: 'Assessment Type', samples: ['Pre', 'Pre', 'Post'], suggestion: 'type' },
    { letter: 'E', name: 'Score', samples: ['44', '47', '70'], suggestion: 'score' },
    {
      letter: 'F',
      name: 'Date Taken',
      samples: ['2026-02-03', '2026-02-03', '2026-04-21'],
      suggestion: 'date',
    },
    { letter: 'G', name: 'Trainer Note', samples: ['Arrived late', 'Strong progress'], suggestion: null },
    { letter: 'H', name: 'Legacy Flag', samples: ['0', '0', '0'], suggestion: null },
  ],
  previewRows: [
    ['P-1001', 'Cohort A', 'Program A', 'Pre', '44', '2026-02-03', 'Arrived late', '0'],
    ['P-1002', 'Cohort A', 'Program A', 'Pre', '47', '2026-02-03', '', '0'],
    ['P-1003', 'Cohort A', 'Program A', 'Post', '70', '2026-04-21', 'Strong progress', '0'],
    ['P-1004', 'Cohort B', 'Program A', 'Pre', '40', '2026-02-10', '', '1'],
    ['P-1005', 'Cohort B', 'Program A', 'Post', '63', '2026-04-28', 'Missed one session', '0'],
    ['P-1006', 'Cohort C', 'Program B', 'Pre', '43', '2026-02-17', '', '0'],
    ['P-1007', 'Cohort C', 'Program B', 'Post', '66', '2026-05-05', 'Needs follow-up', '0'],
    ['P-1008', 'Cohort D', 'Program B', 'Pre', '36', '04-03-2026', '', '1'],
    ['P-1009', 'Cohort D', 'Program C', 'Post', '58', '2026-05-12', '', '0'],
    ['P-1010', 'Cohort E', 'Program C', 'Post', '62', '2026-05-19', 'Strong progress', '0'],
  ],
  findings,
  // Simulated processing interruption: unrelated to the validation findings above.
  processing: {
    rowsRead: 200,
    completed: 197,
    failed: 3,
    failedRows: [73, 74, 75],
    afterRetryCompleted: 200,
  },
};
