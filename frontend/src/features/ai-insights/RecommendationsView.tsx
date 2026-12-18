import { useState } from 'react';
import { StateBox } from './shared';
import { TIcon } from '../../components/icons/TIcon';
import { INSIGHTS } from './fixtures/syntheticInsights';
import { AiFilterBar } from './filters';
import { cohortsInScope, filterInsights, lowestSkill } from './model';
import { gateFor } from './status';
import { useReviews } from './store';
import { useRecEvidence } from './OverviewView';
import type { AiViewProps, Insight } from './types';
import {
  Gate,
  Note,
  ReviewActions,
  Ribbon,
  SimBanner,
  TypeChip,
  ai,
  an,
  tstyles,
  useAi,
  useInsightText,
} from './ui';

const LIMIT: Record<string, string> = { skill: 'lmA', await: 'lmB', theme: 'lmC', none: 'lmD' };
const FOLLOW: Record<string, string> = { skill: 'fu1', await: 'fu4', theme: 'fu2', none: 'fu4' };
const RATIONALE: Record<string, string> = { await: 'R2ra', theme: 'R3ra', none: 'R4ra' };

function RecCard({
  i,
  data,
  open,
  onToggle,
}: {
  i: Insight;
  data: AiViewProps['data'];
  open: boolean;
  onToggle: () => void;
}) {
  const t = useAi();
  const reviews = useReviews();
  const text = useInsightText(data);
  const evid = useRecEvidence(data);
  const status = reviews.review(i.id, i.rs);
  const low = i.k === 'skill' ? lowestSkill(data, i.c) : null;
  const k = i.k ?? 'none';
  const did = `rc-d-${i.id}`;
  return (
    <article
      className={`${tstyles.card} ${ai.ic} ${ai.rc} ${status === 'dismissed' ? ai.dim : ''}`}
      aria-labelledby={`rc-t-${i.id}`}
      id={`rec-${i.id}`}
    >
      <div className={ai.ich}>
        <TypeChip ty="rec" />
        <Ribbon />
      </div>
      <h3 id={`rc-t-${i.id}`}>{text.title(i, low?.k)}</h3>
      <p className={ai.rel}>
        <TIcon name="layers" />
        {t('rc_rel')}: {text.ctx(i)}
      </p>
      <div className={ai.ev}>
        <b>{t('rc_ev')}</b>
        <ul>
          {evid(i).map((e) => (
            <li key={e}>{e}</li>
          ))}
        </ul>
      </div>
      <button type="button" className={ai.more} aria-expanded={open} aria-controls={did} onClick={onToggle}>
        {open ? t('rc_less') : t('rc_more')}
        <TIcon name="down2" />
      </button>
      <div id={did} className={ai.det} hidden={!open}>
        <h4>{t('rc_ra')}</h4>
        <p>{k === 'skill' ? t('R1ra') : t(RATIONALE[k])}</p>
        <h4>{t('rc_lm')}</h4>
        <p>{t(LIMIT[k])}</p>
        <h4>{t('rc_stp')}</h4>
        <p>{t(FOLLOW[k])}</p>
      </div>
      <ReviewActions
        status={status}
        onChange={(v) => reviews.setReview(i.id, v)}
        label={t('d_rs')}
        idPrefix={`rc-${i.id}`}
      />
    </article>
  );
}

export function RecommendationsView({
  data,
  sim,
  filters,
  selection,
  onFilter,
  onSelect,
  onReset,
  onBack,
}: AiViewProps) {
  const t = useAi();
  const reviews = useReviews();
  const text = useInsightText(data);
  const gate = gateFor(sim, 'recs');
  const scope = cohortsInScope(data, filters);
  const [opened, setOpened] = useState<Record<string, boolean>>({});
  const recs = filterInsights(
    INSIGHTS.filter((i) => i.ty === 'rec'),
    scope,
    filters,
    (i) => reviews.review(i.id, i.rs),
    (i) => `${text.title(i, i.k === 'skill' ? lowestSkill(data, i.c)?.k : undefined)} ${text.ctx(i)} ${i.id}`,
  );
  return (
    <div className={an.wrap}>
      <SimBanner sim={sim} onBack={onBack} />
      <AiFilterBar
        data={data}
        filters={filters}
        onChange={onFilter}
        onReset={onReset}
        opts={{ rs: true, count: recs.length }}
      />
      <Note icon="bulb">{t('rc_h')}</Note>
      <div className={an.ct}>
        <div>
          <h2>{t('rc_t')}</h2>
          <p>{t('rc_s')}</p>
        </div>
        <span className={an.nb}>{t('rc_n', { count: recs.length })}</span>
      </div>
      {gate && gate === 'g_mu' ? (
        <Gate k={gate} onBack={onBack} />
      ) : !recs.length ? (
        <StateBox kind="nd" title={t('rc_no')} body={t('st_nr_s')} action="reset" onAction={onReset} />
      ) : (
        <div className={ai.rg}>
          {recs.map((i) => (
            <RecCard
              key={i.id}
              i={i}
              data={data}
              open={opened[i.id] ?? selection.open === i.id}
              onToggle={() => {
                setOpened((o) => ({ ...o, [i.id]: !(o[i.id] ?? selection.open === i.id) }));
                if (selection.open === i.id) onSelect({ open: '' });
              }}
            />
          ))}
        </div>
      )}
      <p className={ai.loc}>
        <TIcon name="lock" />
        {t('rc_ph')}
      </p>
    </div>
  );
}
