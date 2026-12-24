import { useState } from 'react';
import { Outlet, useLocation, type RouteObject } from 'react-router';
import LoginRoute from '../features/login/LoginRoute';
import FoundationPage from '../pages/FoundationPage';
import HomePage from '../pages/HomePage';
import NotFoundPage from '../pages/NotFoundPage';
import { useDocumentLocale } from '../i18n/useLocale';
import RequireSession from './RequireSession';
import { FirstLocationKey } from './transitionFocus';

function Root() {
  useDocumentLocale();
  const { key } = useLocation();
  const [firstKey] = useState(key);
  return (
    <FirstLocationKey value={firstKey}>
      <Outlet />
    </FirstLocationKey>
  );
}

// Development-only previews (simulated states); removed from production builds.
const devRoutes: RouteObject[] = import.meta.env.DEV
  ? [
      {
        path: '/dev/login-preview',
        lazy: async () => ({ Component: (await import('../features/login/preview/LoginPreview')).default }),
      },
      {
        path: '/dev/training-preview/programs',
        lazy: async () => ({
          Component: (await import('../features/training/preview/TrainingPreview')).default,
        }),
      },
      {
        path: '/dev/training-preview/programs/:programId',
        lazy: async () => ({
          Component: (await import('../features/training/preview/TrainingPreview')).default,
        }),
      },
      {
        path: '/dev/training-preview/participants',
        lazy: async () => ({
          Component: (await import('../features/training/preview/TrainingPreview')).default,
        }),
      },
      {
        path: '/dev/training-preview/participants/:participantId',
        lazy: async () => ({
          Component: (await import('../features/training/preview/TrainingPreview')).default,
        }),
      },
      {
        path: '/dev/assessments-preview',
        lazy: async () => ({
          Component: (await import('../features/assessments/preview/AssessmentsPreview')).default,
        }),
      },
      {
        path: '/dev/assessments-preview/records/:recordId',
        lazy: async () => ({
          Component: (await import('../features/assessments/preview/AssessmentsPreview')).default,
        }),
      },
      {
        path: '/dev/assessments-preview/history/:participantId',
        lazy: async () => ({
          Component: (await import('../features/assessments/preview/AssessmentsPreview')).default,
        }),
      },
      {
        path: '/dev/assessments-preview/compare/:participantId/:programId',
        lazy: async () => ({
          Component: (await import('../features/assessments/preview/AssessmentsPreview')).default,
        }),
      },
      {
        path: '/dev/assessments-preview/skills',
        lazy: async () => ({
          Component: (await import('../features/assessments/preview/AssessmentsPreview')).default,
        }),
      },
      {
        path: '/dev/analytics-preview',
        lazy: async () => ({
          Component: (await import('../features/analytics/preview/AnalyticsPreview')).default,
        }),
      },
      {
        path: '/dev/analytics-preview/programs',
        lazy: async () => ({
          Component: (await import('../features/analytics/preview/AnalyticsPreview')).default,
        }),
      },
      {
        path: '/dev/analytics-preview/cohorts',
        lazy: async () => ({
          Component: (await import('../features/analytics/preview/AnalyticsPreview')).default,
        }),
      },
      {
        path: '/dev/analytics-preview/skills',
        lazy: async () => ({
          Component: (await import('../features/analytics/preview/AnalyticsPreview')).default,
        }),
      },
      {
        path: '/dev/analytics-preview/trends',
        lazy: async () => ({
          Component: (await import('../features/analytics/preview/AnalyticsPreview')).default,
        }),
      },
      {
        path: '/dev/ai-insights-preview',
        lazy: async () => ({
          Component: (await import('../features/ai-insights/preview/AiInsightsPreview')).default,
        }),
      },
      {
        path: '/dev/ai-insights-preview/predictions',
        lazy: async () => ({
          Component: (await import('../features/ai-insights/preview/AiInsightsPreview')).default,
        }),
      },
      {
        path: '/dev/ai-insights-preview/nlp',
        lazy: async () => ({
          Component: (await import('../features/ai-insights/preview/AiInsightsPreview')).default,
        }),
      },
      {
        path: '/dev/ai-insights-preview/recommendations',
        lazy: async () => ({
          Component: (await import('../features/ai-insights/preview/AiInsightsPreview')).default,
        }),
      },
      {
        path: '/dev/ai-insights-preview/explainability',
        lazy: async () => ({
          Component: (await import('../features/ai-insights/preview/AiInsightsPreview')).default,
        }),
      },
      {
        path: '/dev/ai-insights-preview/readiness',
        lazy: async () => ({
          Component: (await import('../features/ai-insights/preview/AiInsightsPreview')).default,
        }),
      },
      {
        path: '/dev/skill-passport-preview',
        lazy: async () => ({
          Component: (await import('../features/skill-passport/preview/SkillPassportPreview')).default,
        }),
      },
      {
        path: '/dev/skill-passport-preview/:participantRef',
        lazy: async () => ({
          Component: (await import('../features/skill-passport/preview/SkillPassportPreview')).default,
        }),
      },
      {
        path: '/dev/skill-passport-preview/:participantRef/profile',
        lazy: async () => ({
          Component: (await import('../features/skill-passport/preview/SkillPassportPreview')).default,
        }),
      },
      {
        path: '/dev/skill-passport-preview/:participantRef/evidence',
        lazy: async () => ({
          Component: (await import('../features/skill-passport/preview/SkillPassportPreview')).default,
        }),
      },
      {
        path: '/dev/skill-passport-preview/:participantRef/preview',
        lazy: async () => ({
          Component: (await import('../features/skill-passport/preview/SkillPassportPreview')).default,
        }),
      },
      {
        path: '/dev/reports-preview/*',
        lazy: async () => ({
          Component: (await import('../features/reports/preview/ReportsPreview')).default,
        }),
      },
      {
        path: '/dev/governance-preview/*',
        lazy: async () => ({
          Component: (await import('../features/governance/preview/GovernancePreview')).default,
        }),
      },
      {
        path: '/dev/data-import-preview',
        lazy: async () => ({
          Component: (await import('../features/data-import/preview/DataImportPreview')).default,
        }),
      },
      {
        path: '/dev/dashboard-preview',
        lazy: async () => ({
          Component: (await import('../features/dashboard/preview/DashboardPreview')).default,
        }),
      },
    ]
  : [];

export const routes: RouteObject[] = [
  {
    element: <Root />,
    children: [
      { path: '/', element: <FoundationPage /> },
      { path: '/login', element: <LoginRoute /> },
      { element: <RequireSession />, children: [{ path: '/app', element: <HomePage /> }] },
      ...devRoutes,
      { path: '*', element: <NotFoundPage /> },
    ],
  },
];
