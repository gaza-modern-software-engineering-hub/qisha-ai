import { NAVIGATION, type NavigationGroupConfig, type NavId } from '../components/shell/navigation';

/**
 * Development-preview navigation only. Marks the implemented preview destinations as available
 * (Overview, Data Import, Training Programs, Participants, Assessments, Analytics, AI Insights, Skill Passport, Reports, Governance) and maps them to `/dev/*` routes. Program Details,
 * Participant Profile and the Assessment sub-views are reached from within those previews. Imported solely by preview modules, so it
 * is excluded from production builds. It defines no production route and no authentication.
 */
export const DEV_ROUTES: Partial<Record<NavId, string>> = {
  overview: '/dev/dashboard-preview',
  import: '/dev/data-import-preview',
  programs: '/dev/training-preview/programs',
  participants: '/dev/training-preview/participants',
  assessments: '/dev/assessments-preview',
  analytics: '/dev/analytics-preview',
  ai: '/dev/ai-insights-preview',
  passport: '/dev/skill-passport-preview',
  reports: '/dev/reports-preview',
  governance: '/dev/governance-preview',
};

export const DEV_NAVIGATION: NavigationGroupConfig[] = NAVIGATION.map((group) => ({
  ...group,
  items: group.items.map((item) => ({ ...item, available: item.id in DEV_ROUTES })),
}));
