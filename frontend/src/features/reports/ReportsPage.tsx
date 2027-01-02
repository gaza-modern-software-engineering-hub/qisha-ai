import { useEffect } from 'react';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { ConfigView } from './ConfigView';
import { RpTabs } from './controls';
import { DocumentView } from './DocumentView';
import { OverviewView } from './OverviewView';
import { ReportView } from './ReportView';
import { Hero, StateBox, useTooltip } from './shared';
import type {
  GapBasis,
  ReportConfig,
  ReportTypeId,
  ReportView as View,
  ReportsSim,
  SampleEntry,
} from './types';
import { rp, tstyles, useCtx } from './ui';

const SHORT: Record<View, string> = {
  overview: 'ov',
  config: 'cf',
  training: 'tr',
  skills: 'sk',
  institution: 'in',
  document: 'pv',
};

function Skeleton({ label }: { label: string }) {
  return (
    <div className={`${tstyles.card} ${rp.skel}`} role="status" aria-busy="true" aria-label={label}>
      {Array.from({ length: 6 }, (_, i) => (
        <i key={i} style={{ inlineSize: `${100 - (i % 3) * 12}%`, blockSize: i ? 36 : 22 }} />
      ))}
    </div>
  );
}

/** Config used by the screens: the simulated "partial" state points the scope at the program with missing data. */
export const effectiveConfig = (cfg: ReportConfig, sim: ReportsSim): ReportConfig =>
  sim === 'partial' ? { ...cfg, programId: 'PRG-01', cohort: 'all' } : cfg;

/**
 * Reports page (development preview only). Hero and six section links, then the screen for the current state.
 * Everything shown is derived from the synthetic fixture; nothing here is a backend contract, nothing is saved,
 * generated, exported or sent.
 */
export function ReportsPage({
  data,
  view,
  cfg,
  setCfg,
  sim,
  onRetry,
  onSelectType,
  onOpenSample,
  invalidRef,
}: {
  data: AssessmentDataset;
  view: View;
  cfg: ReportConfig;
  setCfg: (next: ReportConfig) => void;
  sim: ReportsSim;
  onRetry: () => void;
  onSelectType: (id: ReportTypeId) => void;
  onOpenSample: (s: SampleEntry) => void;
  invalidRef?: string;
}) {
  const { t } = useCtx(data);
  const tooltip = useTooltip();
  const short = SHORT[view];
  useEffect(() => {
    const previous = document.title;
    document.title = t('title_doc');
    return () => {
      document.title = previous;
    };
  }, [t]);

  const eff = effectiveConfig(cfg, sim);
  const flags = { forceInsufficient: sim === 'insufficient', restricted: sim === 'restricted' };

  let body: React.ReactNode;
  if (sim === 'loading') body = <Skeleton label={t('ld_a')} />;
  else if (sim === 'error')
    body = (
      <StateBox
        kind="er"
        title={view === 'document' ? t('st_d_t') : t('st_f_t')}
        body={view === 'document' ? t('st_d_s') : t('st_f_s')}
        action="retry"
        onAction={onRetry}
      />
    );
  else if (view === 'overview')
    body = (
      <OverviewView
        data={data}
        cfg={cfg}
        onSelectType={onSelectType}
        onOpenSample={onOpenSample}
        empty={sim === 'empty'}
        noMatch={sim === 'noresults'}
      />
    );
  else if (view === 'config')
    body = <ConfigView data={data} cfg={cfg} setCfg={setCfg} invalidRef={invalidRef} />;
  else if (sim === 'empty') body = <StateBox kind="nd" title={t('st_e2_t')} body={t('st_e2_s')} />;
  else if (sim === 'noresults') body = <StateBox kind="nd" title={t('st_nr2_t')} body={t('st_nr2_s')} />;
  else if (view === 'document') body = <DocumentView data={data} cfg={eff} flags={flags} />;
  else
    body = (
      <ReportView
        data={data}
        cfg={eff}
        kind={view}
        flags={flags}
        partial={sim === 'partial'}
        onGap={(p: { gapReference?: number; gapBasis?: GapBasis }) => setCfg({ ...cfg, ...p })}
      />
    );

  return (
    <div className={`${tstyles.root} ${rp.root}`} {...tooltip.bind}>
      <Hero
        kick={t('kick')}
        title={
          <>
            {t(`h_${short}_a`)} <em>{t(`h_${short}_b`)}</em>
          </>
        }
        sub={t(`hs_${short}`)}
        side={
          <div className={tstyles.qPill} role="note">
            <TIcon name="info" />
            <span>
              <b>{t('pillB')}</b> {t('pillT')}
            </span>
          </div>
        }
      />
      <RpTabs current={view} />
      {body}
      {tooltip.node}
    </div>
  );
}
