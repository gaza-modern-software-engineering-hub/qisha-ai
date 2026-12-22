import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { TIcon } from '../../components/icons/TIcon';
import type { AssessmentDataset } from '../assessments/types';
import { makeNames, type Names } from './names';
import { MIN_PAIRS, an, fmt, fmt1, round1, signed1, tstyles } from './shared';
import type { Lang } from './types';
import rp from './Reports.module.css';

export { rp, tstyles, an };
export const cssVars = (v: Record<string, string | number>) => v as React.CSSProperties;

export type TFn = (key: string, values?: Record<string, string | number>) => string;

/** Translator bound to the `reports` namespace, optionally fixed to the REPORT language (not the UI language). */
export function useRpT(lang?: Lang): TFn {
  const { t, i18n } = useTranslation();
  const tr = (lang ? i18n.getFixedT(lang) : t) as unknown as (
    k: string,
    v?: Record<string, string | number>,
  ) => string;
  return (key, values) => (values ? tr(`reports.${key}`, values) : tr(`reports.${key}`));
}

/** Everything a section needs to render in one language. */
export interface Ctx {
  lang: Lang;
  t: TFn;
  names: Names;
}
export function useCtx(data: AssessmentDataset, lang?: Lang): Ctx {
  const { i18n } = useTranslation();
  const ui: Lang = i18n.language.startsWith('ar') ? 'ar' : 'en';
  const l = lang ?? ui;
  const t = useRpT(lang);
  return { lang: l, t, names: makeNames(data, l) };
}

/** LTR isolate for digits, ids and dates (both languages). */
export const Num = ({ children }: { children: ReactNode }) => <span className={rp.num}>{children}</span>;
export const Ltr = ({ children }: { children: ReactNode }) => <bdi dir="ltr">{children}</bdi>;
export const Missing = ({ t }: { t: TFn }) => <span className={rp.na}>{t('nrec')}</span>;

export const pct = (v: number | null): string => (v === null ? '—' : `${v}%`);

/** "3 of 8" with both numbers as isolates. */
export const Frac = ({ a, b }: { a: number; b: number }) => (
  <span className={rp.frac}>
    <Num>{a}</Num> / <Num>{b}</Num>
  </span>
);

export function Banner({
  tone = 'info',
  icon,
  title,
  children,
}: {
  tone?: 'info' | 'warn' | 'lock';
  icon: string;
  title: ReactNode;
  children?: ReactNode;
}) {
  return (
    <div className={`${rp.ban} ${tone === 'warn' ? rp.warn : tone === 'lock' ? rp.lock : ''}`} role="note">
      <TIcon name={icon} />
      <div>
        <b>{title}</b>
        {children ? <p>{children}</p> : null}
      </div>
    </div>
  );
}

export function Mini({ items }: { items: { label: ReactNode; value: ReactNode; sub?: ReactNode }[] }) {
  return (
    <div className={rp.mini}>
      {items.map((m, i) => (
        <div key={i}>
          <b className={rp.num}>{m.value}</b>
          <span>{m.label}</span>
          {m.sub ? <small>{m.sub}</small> : null}
        </div>
      ))}
    </div>
  );
}

/** Descriptive change chip; a missing change is a hatched dash, never 0. */
export function DeltaR({ v, t, detail }: { v: number | null; t: TFn; detail?: boolean }) {
  if (v === null)
    return (
      <span className={rp.nb}>
        <span aria-hidden="true">—</span>
        <span className={rp.sr}>{t('np0')}</span>
      </span>
    );
  const r = detail ? round1(v) : fmt(v);
  const kind = r > 0 ? '' : r < 0 ? rp.dn : rp.z;
  return (
    <span className={`${rp.chg} ${kind}`}>
      <TIcon name={r > 0 ? 'up' : r < 0 ? 'down' : 'minus'} />
      <Num>{detail ? signed1(v) : `${r > 0 ? '+' : r < 0 ? '−' : ''}${Math.abs(r)}`}</Num>{' '}
      {t('pts', { count: Math.abs(r) })}
    </span>
  );
}

export function PairsText({ n, t, low }: { n: number; t: TFn; low?: boolean }) {
  const flagged = low ?? n < MIN_PAIRS;
  return (
    <span className={`${rp.nb} ${flagged && n > 0 ? rp.lo : ''}`}>
      {flagged && n > 0 ? <TIcon name="warn" /> : null}
      {n === 0 ? t('np0') : t('np', { count: n })}
    </span>
  );
}

export const f1 = (v: number | null): string => fmt1(v);
export const whole = (v: number | null): string => (v === null ? '—' : String(fmt(v)));

/** Native select in the shared control style. */
export function Sel({
  id,
  label,
  value,
  onChange,
  options,
  required,
  describedBy,
  invalid,
}: {
  id: string;
  label: ReactNode;
  value: string;
  onChange: (v: string) => void;
  options: [string, string][];
  required?: boolean;
  describedBy?: string;
  invalid?: boolean;
}) {
  return (
    <div className={an.f}>
      <label className={an.lb} htmlFor={id}>
        {label}
      </label>
      <span className={tstyles.qSel}>
        <select
          id={id}
          value={value}
          required={required}
          aria-describedby={describedBy}
          aria-invalid={invalid || undefined}
          onChange={(e) => onChange(e.target.value)}
        >
          {options.map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </span>
    </div>
  );
}
