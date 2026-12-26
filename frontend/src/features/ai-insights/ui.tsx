import { useId, useState, type CSSProperties, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { an, tipAttr, tstyles, useAnNames } from './shared';
import type { AssessmentDataset } from '../assessments/types';
import { TIcon } from '../../components/icons/TIcon';
import { useLang } from '../../i18n/useLang';
import ai from './AiInsights.module.css';
import { GATE_ICON } from './status';
import type { AiSim, GateKey, Insight, InsightType, ReviewStatus, StatusKind, ThemeKey } from './types';

export { ai, an, tstyles, tipAttr, useAnNames };

export const cssVars = (v: Record<string, string | number>) => v as CSSProperties;

/** Translator bound to the `aiInsights` namespace. Plural keys use i18next `count`. */
export function useAi() {
  const { t } = useTranslation();
  return (key: string, values?: Record<string, string | number>): string =>
    values ? t(`aiInsights.${key}`, values) : t(`aiInsights.${key}`);
}

/** Pick the English or Arabic side of a bilingual literal (used only for invented synthetic text). */
export const useL = () => {
  const lang = useLang();
  return (en: string, ar: string) => (lang === 'ar' ? ar : en);
};

const TYPE_ICON: Record<InsightType, string> = { pred: 'trend', nlp: 'chat', rec: 'bulb' };
const REVIEW_ICON: Record<ReviewStatus, string> = {
  needs: 'user',
  reviewed: 'check',
  deferred: 'clock',
  dismissed: 'close',
};
export const STATUS_ICON: Record<StatusKind, string> = {
  notconf: 'dash2',
  awaitdata: 'hour',
  eval: 'evalx',
  unavail: 'slash',
  preview: 'eye',
};
export const THEME_ICON: Record<ThemeKey, string> = {
  pace: 'clock',
  examples: 'bulb',
  materials: 'book',
  facilitator: 'participants',
  logistics: 'cal',
  assessment: 'check',
};
export const insightRoute: Record<InsightType, 'predictive' | 'nlp' | 'recs'> = {
  pred: 'predictive',
  nlp: 'nlp',
  rec: 'recs',
};

/** Status chip: icon + outline style + label, so colour is never the only signal. */
export function StatusChip({ kind, big }: { kind: StatusKind; big?: boolean }) {
  const t = useAi();
  const label = t(`s_${kind}`);
  const desc = t(`sd_${kind}`);
  return (
    <span
      className={`${ai.st} ${ai[`s_${kind}`]} ${big ? ai.big : ''}`}
      tabIndex={0}
      role="img"
      aria-label={`${label}. ${desc}`}
      data-tt={tipAttr(label, [[desc, '']], t('synf'))}
    >
      <TIcon name={STATUS_ICON[kind]} />
      <span>{label}</span>
    </span>
  );
}

/** Large status value used in KPI cards. */
export function StatusValue({ kind }: { kind: StatusKind }) {
  const t = useAi();
  return (
    <span className={ai.sv}>
      <TIcon name={STATUS_ICON[kind]} />
      {t(`s_${kind}`)}
    </span>
  );
}

export function ReviewChip({ r }: { r: ReviewStatus }) {
  const t = useAi();
  return (
    <span className={`${ai.rs} ${ai[`r_${r}`]}`}>
      <TIcon name={REVIEW_ICON[r]} />
      {t(`rs_${r}`)}
    </span>
  );
}

export function TypeChip({ ty }: { ty: InsightType }) {
  const t = useAi();
  return (
    <span className={`${ai.ty} ${ai[`t_${ty}`]}`}>
      <TIcon name={TYPE_ICON[ty]} />
      {t(`ty_${ty}`)}
    </span>
  );
}

/** "Illustrative" ribbon: hatched + dashed, so an example is never mistaken for a model output. */
export function Ribbon({ k = 'illx' }: { k?: 'illx' | 'synf0' }) {
  const t = useAi();
  return (
    <span className={ai.rb}>
      <TIcon name="flask" />
      {t(k)}
    </span>
  );
}

export const Proposed = () => {
  const t = useAi();
  return <span className={ai.pp}>{t('prop')}</span>;
};

/** A model field that has no value yet: styled as a placeholder, never as data. */
export const Placeholder = ({ children }: { children: ReactNode }) => (
  <span className={ai.ph}>{children}</span>
);

export function DescList({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className={ai.dl}>
      {rows.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export function Bullets({
  keys,
  icon = 'info',
  ok,
  values,
}: {
  keys: string[];
  icon?: string;
  ok?: boolean;
  values?: Record<string, string | number>;
}) {
  const t = useAi();
  return (
    <ul className={ai.ul} data-ok={ok ? '' : undefined}>
      {keys.map((k) => (
        <li key={k}>
          <TIcon name={icon} />
          <span>{t(k, values)}</span>
        </li>
      ))}
    </ul>
  );
}

/** Section heading row shared by cards. */
export function CardHead({
  id,
  title,
  sub,
  right,
}: {
  id: string;
  title: ReactNode;
  sub?: ReactNode;
  right?: ReactNode;
}) {
  return (
    <div className={an.ct}>
      <div>
        <h2 id={id}>{title}</h2>
        {sub ? <p>{sub}</p> : null}
      </div>
      {right}
    </div>
  );
}

export function AiCard({
  title,
  sub,
  right,
  children,
  className,
}: {
  title: ReactNode;
  sub?: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  const id = useId();
  return (
    <section className={`${tstyles.card} ${an.card2} ${className ?? ''}`} aria-labelledby={id}>
      <CardHead id={id} title={title} sub={sub} right={right} />
      {children}
    </section>
  );
}

/**
 * Card with a chart ⇄ table switch (the table is the accessible alternative). Mirrors the Analytics ChartCard, but
 * keeps the AI "illustrative" ribbon on the right.
 */
export function AltCard({
  title,
  sub,
  legend,
  chart,
  table,
  right,
}: {
  title: string;
  sub?: string;
  legend?: ReactNode;
  chart: ReactNode;
  table: ReactNode;
  right?: ReactNode;
}) {
  const t = useAi();
  const id = useId();
  const [asTable, setAsTable] = useState(false);
  return (
    <section className={`${tstyles.card} ${an.card2}`} aria-labelledby={id}>
      <CardHead
        id={id}
        title={title}
        sub={sub}
        right={
          <>
            <div className={an.seg} role="group" aria-label={t('tvl')}>
              <button type="button" aria-pressed={!asTable} onClick={() => setAsTable(false)}>
                <TIcon name="chart" />
                {t('chart')}
              </button>
              <button type="button" aria-pressed={asTable} onClick={() => setAsTable(true)}>
                <TIcon name="table" />
                {t('table')}
              </button>
            </div>
            {right}
          </>
        }
      />
      {asTable ? (
        table
      ) : (
        <>
          {legend}
          {chart}
        </>
      )}
    </section>
  );
}

/** Capability gate: shown instead of a model output. Distinct from loading, empty and error. Never fills in a value. */
export function Gate({
  k,
  onBack,
  compact,
}: {
  k: GateKey;
  onBack?: () => void;
  /** Inside an existing card (no card of its own). */
  compact?: boolean;
}) {
  const t = useAi();
  const body = (
    <div className={tstyles.empty} role="status">
      <span className={tstyles.eic}>
        <TIcon name={GATE_ICON[k]} />
      </span>
      <b>{t(`${k}_t`)}</b>
      <p>{t(`${k}_s`)}</p>
      {onBack ? (
        <div className={tstyles.row}>
          <button type="button" className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`} onClick={onBack}>
            <TIcon name="retry" />
            {t('ready')}
          </button>
        </div>
      ) : null}
    </div>
  );
  return compact ? body : <div className={`${tstyles.card} ${tstyles.qState}`}>{body}</div>;
}

export function SimBanner({ sim, onBack }: { sim: AiSim; onBack: () => void }) {
  const t = useAi();
  const key = { modelunavail: 'sb_mu', insufficient: 'sb_ins', awaitval: 'sb_av', explunavail: 'sb_eu' }[
    sim as 'modelunavail' | 'insufficient' | 'awaitval' | 'explunavail'
  ];
  if (!key) return null;
  return (
    <div className={ai.sb} role="status">
      <TIcon name="info" />
      <span>{t(key)}</span>
      <button type="button" onClick={onBack}>
        {t('back')}
      </button>
    </div>
  );
}

export const Note = ({ icon = 'flask', children }: { icon?: string; children: ReactNode }) => (
  <div className={ai.note}>
    <TIcon name={icon} />
    <b>{children}</b>
  </div>
);

export const LocalNote = () => {
  const t = useAi();
  return (
    <p className={ai.loc}>
      <TIcon name="lock" />
      {t('ac_sim')}
    </p>
  );
};

/** Review / defer / dismiss buttons: local, temporary simulation. Nothing is saved, sent or acted on. */
export function ReviewActions({
  status,
  onChange,
  label,
  idPrefix,
}: {
  status: ReviewStatus;
  onChange: (v: ReviewStatus) => void;
  label: string;
  idPrefix: string;
}) {
  const t = useAi();
  if (status !== 'needs')
    return (
      <div className={ai.act}>
        <ReviewChip r={status} />
        <button
          type="button"
          className={ai.btn}
          data-testid={`${idPrefix}-undo`}
          onClick={() => onChange('needs')}
        >
          <TIcon name="retry" />
          {t('ac_un')}
        </button>
      </div>
    );
  return (
    <div className={ai.act} role="group" aria-label={label}>
      <button type="button" className={`${ai.btn} ${ai.pr}`} onClick={() => onChange('reviewed')}>
        <TIcon name="check" />
        {t('ac_rv')}
      </button>
      <button type="button" className={ai.btn} onClick={() => onChange('deferred')}>
        <TIcon name="clock" />
        {t('ac_df')}
      </button>
      <button type="button" className={ai.btn} onClick={() => onChange('dismissed')}>
        <TIcon name="close" />
        {t('ac_ds')}
      </button>
    </div>
  );
}

/** Localised names for the shared dataset plus helpers for insight titles. */
export function useInsightText(data: AssessmentDataset) {
  const nm = useAnNames(data);
  const t = useAi();
  const l = useL();
  const lowName = (k: string | undefined) => (k ? nm.skill(k as Parameters<typeof nm.skill>[0]) : '—');
  return {
    nm,
    ctx: (i: Insight) => `${nm.program(data.cohorts[i.c].programId)} · ${nm.cohort(i.c)}`,
    title: (i: Insight, lowestSkillKey?: string) => {
      if (i.ty === 'pred')
        return l(`Illustrative prediction · ${nm.cohort(i.c)}`, `تنبؤ توضيحي · ${nm.cohort(i.c)}`);
      if (i.ty === 'nlp') return `${t(`th_${i.th}`)} · ${nm.cohort(i.c)}`;
      if (i.k === 'skill') return t('rcsk', { s: lowName(lowestSkillKey) });
      return t(`R${Number(i.id.slice(2))}t`);
    },
  };
}

export function SampleN({ n }: { n: number }) {
  const t = useAi();
  return <>{t('sample_n', { n })}</>;
}
