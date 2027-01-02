import type { ReportTypeId, SectionId } from './types';

export interface ReportTypeDef {
  id: ReportTypeId;
  group: 'training' | 'skills' | 'institution' | null;
  icon: string;
  /** A specific program is required (not "all programs"). */
  needsProgram: boolean;
  /** Default sections. The category list is provisionally approved, not final production rules. */
  sections: SectionId[];
  /** True when no real outputs exist: the category is shown but cannot be configured or previewed. */
  unavailable?: boolean;
}

export const REPORT_TYPES: ReportTypeDef[] = [
  {
    id: 'training',
    group: 'training',
    icon: 'target',
    needsProgram: true,
    sections: [
      'summary',
      'program',
      'enrol',
      'progress',
      'coverage',
      'paired',
      'cohorts',
      'limits',
      'sources',
    ],
  },
  {
    id: 'cohort',
    group: 'training',
    icon: 'participants',
    needsProgram: true,
    sections: ['summary', 'program', 'coverage', 'paired', 'cohorts', 'limits', 'sources'],
  },
  {
    id: 'compare',
    group: 'training',
    icon: 'layers',
    needsProgram: false,
    sections: ['summary', 'coverage', 'paired', 'cohorts', 'skills', 'limits', 'sources'],
  },
  {
    id: 'skillgap',
    group: 'skills',
    icon: 'chart',
    needsProgram: false,
    sections: ['summary', 'skills', 'gaps', 'evidence', 'passport', 'limits', 'sources'],
  },
  {
    id: 'progress',
    group: 'skills',
    icon: 'pulse',
    needsProgram: false,
    sections: ['summary', 'progress', 'partprog', 'evidence', 'passport', 'limits', 'sources'],
  },
  {
    id: 'institution',
    group: 'institution',
    icon: 'reports',
    needsProgram: false,
    sections: ['summary', 'portfolio', 'enrol', 'coverage', 'skills', 'insights', 'limits', 'sources'],
  },
  { id: 'ai', group: null, icon: 'spark', needsProgram: false, sections: [], unavailable: true },
];

export const TYPE_BY_ID = Object.fromEntries(REPORT_TYPES.map((r) => [r.id, r])) as Record<
  ReportTypeId,
  ReportTypeDef
>;

export interface SectionDef {
  id: SectionId;
  required: boolean;
  /** 'all' or the types that may include the section. */
  types: 'all' | ReportTypeId[];
}

export const SECTIONS: SectionDef[] = [
  { id: 'summary', required: false, types: 'all' },
  { id: 'program', required: false, types: ['training', 'cohort'] },
  { id: 'enrol', required: false, types: ['training', 'cohort', 'compare', 'institution', 'progress'] },
  { id: 'progress', required: false, types: ['training', 'cohort', 'progress', 'institution'] },
  {
    id: 'coverage',
    required: false,
    types: ['training', 'cohort', 'compare', 'institution', 'skillgap', 'progress'],
  },
  { id: 'paired', required: false, types: ['training', 'cohort', 'compare'] },
  { id: 'cohorts', required: false, types: ['training', 'cohort', 'compare', 'institution'] },
  { id: 'skills', required: false, types: ['compare', 'skillgap', 'progress', 'institution'] },
  { id: 'gaps', required: false, types: ['skillgap'] },
  { id: 'evidence', required: false, types: ['skillgap', 'progress'] },
  { id: 'partprog', required: false, types: ['progress', 'skillgap'] },
  { id: 'passport', required: false, types: ['skillgap', 'progress'] },
  { id: 'portfolio', required: false, types: ['institution'] },
  { id: 'insights', required: false, types: ['institution'] },
  { id: 'limits', required: true, types: 'all' },
  { id: 'sources', required: true, types: 'all' },
];

export const sectionDef = (id: SectionId): SectionDef => SECTIONS.find((s) => s.id === id)!;

export const allowedSections = (type: ReportTypeId): SectionDef[] =>
  SECTIONS.filter((s) => s.types === 'all' || s.types.includes(type));
