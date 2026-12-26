import type { AssessmentDataset, CohortKey, SkillKey } from '../assessments/types';
import type { Lang } from './types';

/** Program, cohort and skill names for an explicit language (the report language can differ from the UI language). */
export function makeNames(data: AssessmentDataset, lang: Lang) {
  const i = lang === 'ar' ? 1 : 0;
  return {
    program: (id: string): string => {
      const p = data.programs.find((x) => x.id === id);
      return p ? (i ? p.ar : p.en) : id;
    },
    cohort: (c: string): string => data.cohorts[c as CohortKey]?.names[i] ?? c,
    skill: (k: SkillKey): string => data.skills[k][i],
  };
}
export type Names = ReturnType<typeof makeNames>;
