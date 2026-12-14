import { useEffect, useMemo, useRef } from 'react';
import { Link, useLocation } from 'react-router';
import { useShell } from '../../components/shell/ShellContext';
import { styles as astyles, useCenterActive } from '../assessments/ui';
import { TIcon } from '../training/icons';
import { Hero, Skeleton, StateBox } from '../training/ui';
import { CohortsView } from './CohortsView';
import { FilterBar } from './FilterBar';
import { aggregate, scope } from './metrics';
import { OverviewView } from './OverviewView';
import { analyticsPaths } from './paths';
import { ProgramsView } from './ProgramsView';
import { SkillGapsView } from './SkillGapsView';
import { TrendsView } from './TrendsView';
import type { AnalyticsSim, AnalyticsView } from './types';
import { useAnalyticsFilters } from './useAnalyticsFilters';
import { tstyles, styles, useAn } from './ui';
import type { AssessmentDataset } from '../assessments/types';

const TABS: { id: AnalyticsView; key: string; icon: string }[] = [
  { id: 'overview', key: 't_ov', icon: 'overview' },
  { id: 'programs', key: 't_pc', icon: 'programs' },
  { id: 'cohorts', key: 't_ca', icon: 'layers' },
  { id: 'skills', key: 't_sg', icon: 'target' },
  { id: 'trends', key: 't_tr', icon: 'trend' },
];

export function AnalyticsPage({
  data,
  view,
  sim,
  onRetry,
}: {
  data: AssessmentDataset;
  view: AnalyticsView;
  sim: AnalyticsSim;
  onRetry: () => void;
}) {
  const t = useAn();
  const { search } = useLocation();
  const { notify } = useShell();
  const navRef = useRef<HTMLElement>(null);
  useCenterActive(navRef, view);
  const { filters, update, reset } = useAnalyticsFilters(data);

  // Program comparison owns its program selection, so the global program filter is ignored (and disabled) there.
  const programOwned = view === 'programs';
  const es = useMemo(() => scope(data, filters, programOwned), [data, filters, programOwned]);
  const agg = useMemo(() => aggregate(es), [es]);

  // Announce the view once it is shown (route changes are links, so focus lands on the h1 via <Hero>).
  const title = t('title');
  useEffect(() => {
    document.title = title;
  }, [title]);

  const doReset = () => {
    reset();
    notify(t('reset_done'));
  };

  let body;
  if (sim === 'loading')
    body = (
      <div role="status" aria-label={t('ld_a')}>
        <Skeleton kind="cards" />
      </div>
    );
  else if (sim === 'failure')
    body = <StateBox kind="er" title={t('st_f_t')} body={t('st_f_s')} action="retry" onAction={onRetry} />;
  else if (sim === 'empty' || data.enrolments.length === 0)
    body = <StateBox kind="nd" title={t('st_e_t')} body={t('st_e_s')} />;
  else if (es.length === 0 || sim === 'noresults')
    body = <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={doReset} />;
  else {
    const props = { data, es, filters, forceInsufficient: sim === 'insufficient' };
    body =
      view === 'programs' ? (
        <ProgramsView {...props} />
      ) : view === 'cohorts' ? (
        <CohortsView {...props} />
      ) : view === 'skills' ? (
        <SkillGapsView {...props} />
      ) : view === 'trends' ? (
        <TrendsView {...props} />
      ) : (
        <OverviewView {...props} />
      );
  }

  return (
    <div className={`${tstyles.root} ${styles.touch}`}>
      <Hero
        kick={t('kick')}
        title={
          <>
            {t('h1a')} <em>{t('h1b')}</em>
          </>
        }
        sub={t('hs')}
        side={
          <div className={tstyles.qPill} role="note">
            <TIcon name="info" />
            <span>
              <b>{t('pillB')}</b> {t('pillT')}
            </span>
          </div>
        }
        extra={
          <nav ref={navRef} className={astyles.tabs} aria-label={t('tabs')}>
            {TABS.map((x) => (
              <Link
                key={x.id}
                to={{ pathname: analyticsPaths[x.id], search }}
                aria-current={x.id === view ? 'page' : undefined}
              >
                <TIcon name={x.icon} />
                {t(x.key)}
              </Link>
            ))}
          </nav>
        }
      />
      {sim === 'loading' || sim === 'failure' || sim === 'empty' ? null : (
        <FilterBar
          data={data}
          filters={filters}
          onChange={update}
          onReset={doReset}
          programDisabled={programOwned}
          scopeCount={es.length}
          pairCount={agg.pairs}
        />
      )}
      {body}
    </div>
  );
}
