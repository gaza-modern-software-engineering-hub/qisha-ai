import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import type { NavId } from '../../../components/shell/navigation';
import { PageContent } from '../../../components/shell/PageContent';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { useReducedMotion } from '../../login/useReducedMotion';
import { Dashboard } from '../Dashboard';
import { syntheticDashboard } from '../fixtures/syntheticDashboard';
import { DEFAULT_FILTERS, type DashboardFilters, type DashboardStatus } from '../types';
import styles from './DashboardPreview.module.css';

/** Preview-only top-bar controls: they have no behaviour, so they just show a toast. */
function PreviewTopBarControls() {
  const { t } = useTranslation();
  const { notify } = useShell();
  const toast = () => notify(t('shell.previewToast'));
  return (
    <>
      <TopBarIconButton label={t('shell.notifications')} icon="bell" dot onClick={toast} />
      <UserChip name={t('shell.demoUser')} onClick={toast} />
    </>
  );
}

function PreviewBody() {
  const { t } = useTranslation();
  const { notify } = useShell();
  const reduced = useReducedMotion();
  const [filters, setFilters] = useState<DashboardFilters>(DEFAULT_FILTERS);
  const [forced, setForced] = useState<DashboardStatus>('ready');
  const [simulating, setSimulating] = useState(false);
  const timer = useRef<number>(0);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  // Simulated loading after a filter change (preview only; real loading must follow real data fetching).
  const onFilters = (next: DashboardFilters) => {
    setFilters(next);
    setSimulating(true);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setSimulating(false), reduced ? 120 : 650);
  };

  const status: DashboardStatus = forced !== 'ready' ? forced : simulating ? 'loading' : 'ready';
  const reset = () => {
    setForced('ready');
    onFilters(DEFAULT_FILTERS);
  };

  return (
    <>
      <PageContent>
        <Dashboard
          dataset={syntheticDashboard}
          filters={filters}
          onFiltersChange={onFilters}
          status={status}
          onResetFilters={reset}
          onQuickAction={() => notify(t('shell.previewToast'))}
          onAiUnavailable={() => notify(t('shell.previewToast'))}
        />
      </PageContent>
      <aside className={styles.panel} aria-label="Development preview controls">
        <b>DEV PREVIEW</b>
        <span>Not product UI · synthetic data · no authentication</span>
        <div role="group" aria-label="Simulated state">
          {(['ready', 'loading', 'empty'] as const).map((s) => (
            <button key={s} type="button" aria-pressed={forced === s} onClick={() => setForced(s)}>
              {s}
            </button>
          ))}
        </div>
      </aside>
    </>
  );
}

/** Development-only route (/dev/dashboard-preview). Not available in production builds. */
export default function DashboardPreview() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody />
    </AppShell>
  );
}
