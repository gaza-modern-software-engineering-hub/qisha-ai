/** Clearly synthetic sample values used only by the illustrative analytics cards. */
export const SKILL_SCORES: ReadonlyArray<readonly [before: number, after: number]> = [
  [34, 61],
  [41, 66],
  [29, 58],
  [38, 57],
  [45, 72],
];

export const VISIBLE_SKILL_ROWS = 4;
export const KPI = { learners: 128, medianChange: '+24', complete: '86%' } as const;
export const COHORT = { median: 72, delta: '+6' } as const;
