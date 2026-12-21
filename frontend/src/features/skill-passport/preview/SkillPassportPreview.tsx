import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useParams } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { syntheticAdapter } from '../../assessments/adapter';
import styles from '../../training/preview/TrainingPreview.module.css';
import { spPaths, viewFromPath } from '../paths';
import { SkillPassportPage } from '../SkillPassportPage';
import type { SpSim } from '../types';

const SIMS: SpSim[] = ['ready', 'loading', 'empty', 'error', 'noresults'];
/** Documented synthetic scenarios (participant references from the Phase 10 handoff). */
const SCENARIOS: [string, string][] = [
  ['P-1022', 'missing data'],
  ['P-1001', 'insufficient evidence'],
  ['P-1009', 'partial skill history'],
  ['P-1002', 'complete, multi-program'],
  ['P-1013', 'two pre-only programs'],
  ['P-1020', 'multi-program'],
];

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
  const { pathname } = useLocation();
  const { participantRef } = useParams();
  const navigate = useNavigate();
  const [sim, setSim] = useState<SpSim>('ready');
  const view = viewFromPath(pathname);
  return (
    <>
      <PageContent>
        <SkillPassportPage
          data={syntheticAdapter.getDataset()}
          view={view}
          participantRef={participantRef}
          sim={sim}
          onRetry={() => setSim('ready')}
        />
      </PageContent>
      <aside className={styles.panel} aria-label="Development preview controls">
        <b>DEV PREVIEW</b>
        <span>Not product UI · synthetic data · no scoring contract · no real operations</span>
        <div role="group" aria-label="Simulated state">
          {SIMS.map((s) => (
            <button key={s} type="button" aria-pressed={sim === s} onClick={() => setSim(s)}>
              {s}
            </button>
          ))}
        </div>
        <div role="group" aria-label="Scenario participant">
          {SCENARIOS.map(([ref, label]) => (
            <button
              key={ref}
              type="button"
              aria-pressed={participantRef === ref}
              title={label}
              onClick={() => {
                setSim('ready');
                void navigate(spPaths.passport(ref));
              }}
            >
              {ref} · {label}
            </button>
          ))}
        </div>
      </aside>
    </>
  );
}

/** Development-only previews (/dev/skill-passport-preview/*). Not available in production builds. */
export default function SkillPassportPreview() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      currentId="passport"
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody />
    </AppShell>
  );
}
