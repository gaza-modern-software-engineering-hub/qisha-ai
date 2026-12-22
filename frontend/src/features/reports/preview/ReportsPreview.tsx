import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useSearchParams } from 'react-router';
import { DEV_NAVIGATION, DEV_ROUTES } from '../../../app/devNavigation';
import { AppShell } from '../../../components/shell/AppShell';
import { PageContent } from '../../../components/shell/PageContent';
import type { NavId } from '../../../components/shell/navigation';
import { useShell } from '../../../components/shell/ShellContext';
import { TopBarIconButton, UserChip } from '../../../components/shell/TopBar';
import { useLang } from '../../../i18n/useLang';
import { syntheticAdapter } from '../../assessments/adapter';
import styles from '../../training/preview/TrainingPreview.module.css';
import { SAMPLES } from '../fixtures/samples';
import { defaultConfig, sampleConfig, setType } from '../model';
import { viewFromPath } from '../paths';
import { ReportsPage } from '../ReportsPage';
import type { ReportConfig, ReportsSim } from '../types';

const SIMS: ReportsSim[] = [
  'ready',
  'loading',
  'empty',
  'error',
  'noresults',
  'insufficient',
  'partial',
  'restricted',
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
  const lang = useLang();
  const [params] = useSearchParams();
  const [cfg, setCfg] = useState<ReportConfig>(() => defaultConfig(lang));
  const [sim, setSim] = useState<ReportsSim>('ready');
  const view = viewFromPath(pathname);
  const sampleRef = params.get('sample');
  const sample = sampleRef ? SAMPLES.find((s) => s.id === sampleRef) : undefined;
  const applied = useRef<string | null>(null);

  // `?sample=S-0x` opens an illustrative sample as a configuration. An unknown reference is reported, never replaced.
  useEffect(() => {
    if (sample && sample.status !== 'ua' && applied.current !== sample.id) {
      applied.current = sample.id;
      setCfg(sampleConfig(sample, lang));
    }
  }, [sample, lang]);

  return (
    <>
      <PageContent>
        <ReportsPage
          data={syntheticAdapter.getDataset()}
          view={view}
          cfg={cfg}
          setCfg={setCfg}
          sim={sim}
          onRetry={() => setSim('ready')}
          onSelectType={(id) => setCfg((c) => setType(c, id))}
          onOpenSample={(s) => setCfg(sampleConfig(s, lang))}
          invalidRef={sampleRef && !sample ? sampleRef : undefined}
        />
      </PageContent>
      <aside className={styles.panel} aria-label="Development preview controls">
        <b>DEV PREVIEW</b>
        <span>Not product UI · synthetic data · no export, persistence or authorization</span>
        <div role="group" aria-label="Simulated state">
          {SIMS.map((s) => (
            <button key={s} type="button" aria-pressed={sim === s} onClick={() => setSim(s)}>
              {s}
            </button>
          ))}
        </div>
      </aside>
    </>
  );
}

/** Development-only previews (/dev/reports-preview/*). Not available in production builds. */
export default function ReportsPreview() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const onNavigate = (id: NavId) => {
    const to = DEV_ROUTES[id];
    if (to) void navigate(to);
  };
  return (
    <AppShell
      groups={DEV_NAVIGATION}
      currentId="reports"
      footerNote={t('dashboard.previewNote')}
      topBarTrailing={<PreviewTopBarControls />}
      onNavigate={onNavigate}
    >
      <PreviewBody />
    </AppShell>
  );
}
