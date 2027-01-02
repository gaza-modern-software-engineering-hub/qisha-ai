import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ActivityCard } from './components/ActivityCard';
import { AiInsightsCard } from './components/AiInsightsCard';
import { HeroWelcome } from './components/HeroWelcome';
import { KpiCards } from './components/KpiCards';
import { PrePostCard } from './components/PrePostCard';
import { ProgressCard } from './components/ProgressCard';
import { QuickActions } from './components/QuickActions';
import { SkillGapCard } from './components/SkillGapCard';
import { buildDashboardModel } from './model';
import { TooltipProvider } from './tooltip';
import type { DashboardDataset, DashboardFilters, DashboardStatus } from './types';
import { useReducedMotion } from '../login/useReducedMotion';
import styles from './Dashboard.module.css';

export interface DashboardProps {
  /** Frontend dataset (synthetic fixture today). Not an API contract. */
  dataset: DashboardDataset;
  filters: DashboardFilters;
  onFiltersChange: (next: DashboardFilters) => void;
  /** Loading/empty are driven by the host (data fetching later); this component holds no simulation. */
  status?: DashboardStatus;
  onResetFilters: () => void;
  onQuickAction?: (id: string) => void;
  onAiUnavailable?: () => void;
}

/**
 * Dashboard page content. Reusable and route-agnostic: it renders inside an AppShell's PageContent and
 * performs no authentication, fetching or navigation.
 */
export function Dashboard({
  dataset,
  filters,
  onFiltersChange,
  status = 'ready',
  onResetFilters,
  onQuickAction,
  onAiUnavailable,
}: DashboardProps) {
  const { t } = useTranslation();
  const reduced = useReducedMotion();
  const model = useMemo(() => buildDashboardModel(dataset, filters), [dataset, filters]);

  // Entrance animations run once the data is ready, then are released so later re-renders never replay them.
  const [play, setPlay] = useState(true);
  const [seenStatus, setSeenStatus] = useState(status);
  if (seenStatus !== status) {
    setSeenStatus(status);
    if (status === 'ready') setPlay(true);
  }
  useEffect(() => {
    if (status !== 'ready') return;
    const id = window.setTimeout(() => setPlay(false), 2200);
    return () => window.clearTimeout(id);
  }, [status]);

  useEffect(() => {
    document.title = t('dashboard.title');
  }, [t]);

  const animate = play && !reduced && status === 'ready';
  return (
    <TooltipProvider>
      <HeroWelcome filters={filters} onChange={onFiltersChange} />
      <div
        className={styles.bento}
        data-play={(play && !reduced) || undefined}
        aria-busy={status === 'loading'}
      >
        <span className={styles.srOnly} role="status">
          {status === 'loading' ? t('dashboard.states.loading') : ''}
        </span>
        <KpiCards model={model} status={status} animate={animate} />
        <PrePostCard cohorts={model.cohorts} status={status} onReset={onResetFilters} />
        <SkillGapCard
          skills={model.skills}
          reference={model.referenceLevel}
          status={status}
          onReset={onResetFilters}
        />
        <ProgressCard progress={model.progress} status={status} onReset={onResetFilters} />
        <ActivityCard items={model.activityIds} status={status} onReset={onResetFilters} />
        <AiInsightsCard onUnavailable={onAiUnavailable} />
        <QuickActions onAction={onQuickAction} />
      </div>
    </TooltipProvider>
  );
}
