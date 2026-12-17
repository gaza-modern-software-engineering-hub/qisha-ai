import { useEffect, useRef } from 'react';
import { Link, useLocation } from 'react-router';
import { useShell } from '../../components/shell/ShellContext';
import { styles as astyles, useCenterActive } from '../assessments/ui';
import type { AssessmentDataset } from '../assessments/types';
import { TIcon } from '../training/icons';
import { Hero, Skeleton, StateBox } from '../training/ui';
import { ExplainView } from './ExplainView';
import { NlpView } from './NlpView';
import { OverviewView } from './OverviewView';
import { PredictiveView } from './PredictiveView';
import { ReadinessView } from './ReadinessView';
import { RecommendationsView } from './RecommendationsView';
import { aiPaths } from './paths';
import { resetReviews, useReviews } from './store';
import type { AiSim, AiView } from './types';
import { useAiParams } from './useAiParams';
import { ai, tstyles, useAi } from './ui';
import { styles as an } from '../analytics/ui';

const TABS: { id: AiView; key: string; icon: string; short: string }[] = [
  { id: 'overview', key: 't_ov', icon: 'overview', short: 'ov' },
  { id: 'predictive', key: 't_pr', icon: 'trend', short: 'pr' },
  { id: 'nlp', key: 't_nl', icon: 'chat', short: 'nl' },
  { id: 'recs', key: 't_rc', icon: 'bulb', short: 'rc' },
  { id: 'explain', key: 't_xp', icon: 'eye', short: 'xp' },
  { id: 'readiness', key: 't_rd', icon: 'shield', short: 'rd' },
];

/**
 * AI Insights page (development preview only). Mirrors the Analytics page: hero with view tabs, then the view for
 * the current state. Nothing here calls a model; every output is a labelled illustrative example.
 */
export function AiInsightsPage({
  data,
  view,
  sim,
  onBack,
}: {
  data: AssessmentDataset;
  view: AiView;
  sim: AiSim;
  onBack: () => void;
}) {
  const t = useAi();
  const { search: rawSearch } = useLocation();
  const { notify } = useShell();
  const navRef = useRef<HTMLElement>(null);
  useCenterActive(navRef, view);
  const { filters, selection, update, select, reset, search } = useAiParams(data);
  const reviews = useReviews();
  const tab = TABS.find((x) => x.id === view) ?? TABS[0];

  useEffect(() => {
    document.title = t('title');
  }, [t]);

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
  else if (sim === 'error')
    body = <StateBox kind="er" title={t('st_f_t')} body={t('st_f_s')} action="retry" onAction={onBack} />;
  else if (sim === 'empty' || data.enrolments.length === 0)
    body = <StateBox kind="nd" title={t('st_e_t')} body={t('st_e_s')} />;
  else if (sim === 'noresults')
    body = <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={doReset} />;
  else {
    const props = {
      data,
      sim,
      filters,
      selection,
      search,
      onFilter: update,
      onSelect: select,
      onReset: doReset,
      onBack,
    };
    body =
      view === 'predictive' ? (
        <PredictiveView {...props} />
      ) : view === 'nlp' ? (
        <NlpView {...props} />
      ) : view === 'recs' ? (
        <RecommendationsView {...props} />
      ) : view === 'explain' ? (
        <ExplainView {...props} />
      ) : view === 'readiness' ? (
        <ReadinessView {...props} />
      ) : (
        <OverviewView {...props} />
      );
  }

  return (
    <div className={`${tstyles.root} ${ai.root} ${an.touch}`}>
      <Hero
        kick={t('kick')}
        title={
          <>
            {t(`hv_${tab.short}_a`)} <em>{t(`hv_${tab.short}_b`)}</em>
          </>
        }
        sub={t(
          view === 'overview'
            ? 'hs'
            : `hs_${{ predictive: 'p', nlp: 'n', recs: 'r', explain: 'x', readiness: 'd' }[view]}`,
        )}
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
                to={{ pathname: aiPaths[x.id], search: rawSearch }}
                aria-current={x.id === view ? 'page' : undefined}
              >
                <TIcon name={x.icon} />
                {t(x.key)}
              </Link>
            ))}
          </nav>
        }
      />
      {body}
      {reviews.touched ? (
        <div className={an.wrap} style={{ marginBlockStart: 12 }}>
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            onClick={() => resetReviews()}
          >
            <TIcon name="retry" />
            {t('rs_reset')}
          </button>
        </div>
      ) : null}
    </div>
  );
}
