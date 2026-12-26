import { useRef, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router';
import { TIcon } from '../../components/icons/TIcon';
import { useLang } from '../../i18n/useLang';
import type { AssessmentDataset, CohortKey, SkillKey } from '../assessments/types';
import { Sel } from './controls';
import { buildPassport, listParticipants, summarise, type EvidenceStatus, type Scope } from './model';
import { spPaths } from './paths';
import { StateBox, an, tstyles, useNames } from './shared';
import {
  EvidenceBadge,
  IsoDate,
  Ltr,
  MissingCell,
  Pagination,
  ResponsiveTable,
  cssVars,
  sp,
  useSp,
  type Column,
} from './ui';

export const PAGE_SIZE = 8;

interface Filters {
  q: string;
  prog: string;
  coh: string;
  skill: string;
  ev: string;
}
const NO_FILTERS: Filters = { q: '', prog: 'all', coh: 'all', skill: 'all', ev: 'all' };
const KEYS = ['q', 'prog', 'coh', 'skill', 'ev'] as const;

/** Filters and page live in the URL. Any filter change returns to page 1. */
function useOverviewParams() {
  const [params, setParams] = useSearchParams();
  const filters: Filters = {
    q: params.get('q') ?? '',
    prog: params.get('prog') ?? 'all',
    coh: params.get('coh') ?? 'all',
    skill: params.get('skill') ?? 'all',
    ev: params.get('ev') ?? 'all',
  };
  const page = Math.max(1, Number(params.get('page')) || 1);
  const update = (patch: Partial<Filters>) => {
    const next = new URLSearchParams(params);
    for (const [k, v] of Object.entries(patch)) {
      if (!v || v === 'all') next.delete(k);
      else next.set(k, v);
    }
    next.delete('page');
    setParams(next, { replace: true });
  };
  const setPage = (p: number) => {
    const next = new URLSearchParams(params);
    if (p <= 1) next.delete('page');
    else next.set('page', String(p));
    setParams(next, { replace: true });
  };
  const reset = () => setParams(new URLSearchParams(), { replace: true });
  return { filters, page, update, setPage, reset };
}

export const hasFilters = (f: Filters) => KEYS.some((k) => f[k] !== NO_FILTERS[k] && f[k].trim() !== '');

const matchesQuery = (ref: string, q: string) => {
  const s = q.trim().toLowerCase();
  if (!s) return true;
  const r = ref.toLowerCase();
  return r.includes(s) || r.replace('p-', '').includes(s);
};

export function OverviewView({ data }: { data: AssessmentDataset }) {
  const t = useSp();
  const names = useNames(data);
  const lang = useLang();
  const { filters, page, update, setPage, reset } = useOverviewParams();
  const searchRef = useRef<HTMLInputElement>(null);

  const scope: Scope = {
    programId: filters.prog,
    cohort: filters.coh,
    skill: filters.skill === 'all' ? undefined : filters.skill,
  };
  const everyone = listParticipants(data);
  const list = listParticipants(data, scope).filter(
    (r) =>
      matchesQuery(r, filters.q) &&
      (filters.ev === 'all' || buildPassport(data, r, scope).status === (filters.ev as EvidenceStatus)),
  );
  const sum = summarise(data, list, scope);
  const enrolmentCount = list.reduce((n, r) => n + buildPassport(data, r, scope).enrolments.length, 0);
  const latest = list.reduce<string | null>((m, r) => {
    const d = buildPassport(data, r, scope).latestRecordedDate;
    return d && (!m || d > m) ? d : m;
  }, null);
  const pct = (n: number) => (list.length ? Math.round((n / list.length) * 100) : null);

  const pages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
  const cur = Math.min(page, pages);
  const from = (cur - 1) * PAGE_SIZE;
  const rows = list.slice(from, from + PAGE_SIZE);

  const programIds = data.programs.filter((p) => data.enrolments.some((e) => e.programId === p.id));
  const cohorts = (Object.keys(data.cohorts) as CohortKey[]).filter(
    (c) =>
      data.enrolments.some((e) => e.cohort === c) &&
      (filters.prog === 'all' || data.cohorts[c].programId === filters.prog),
  );
  const skills = Object.keys(data.skills) as SkillKey[];

  const chips: [keyof Filters, string][] = [];
  if (filters.prog !== 'all') chips.push(['prog', names.programById(filters.prog)]);
  if (filters.coh !== 'all') chips.push(['coh', names.cohort(filters.coh as CohortKey)]);
  if (filters.skill !== 'all') chips.push(['skill', names.skill(filters.skill as SkillKey)]);
  if (filters.ev !== 'all') chips.push(['ev', t(`ev_${filters.ev}`)]);
  if (filters.q.trim()) chips.push(['q', `“${filters.q.trim()}”`]);

  const kpis: { icon: string; label: string; value: number; sub: ReactNode; bar: number | null }[] = [
    {
      icon: 'participants',
      label: t('k_pt'),
      value: sum.participants,
      sub: t('k_pt_s', { n: enrolmentCount }),
      bar: null,
    },
    {
      icon: 'check',
      label: t('ev_available'),
      value: sum.available,
      sub: t('k_a_s'),
      bar: pct(sum.available),
    },
    { icon: 'pulse', label: t('ev_partial'), value: sum.partial, sub: t('k_p_s'), bar: pct(sum.partial) },
    {
      icon: 'book',
      label: t('ev_unavailable'),
      value: sum.unavailable,
      sub: t('k_u_s'),
      bar: pct(sum.unavailable),
    },
    {
      icon: 'assessments',
      label: t('k_rc'),
      value: sum.recordedAssessments,
      sub: latest ? (
        <>
          {t('k_rc_s')} <IsoDate d={latest} />
        </>
      ) : (
        t('k_rc_0')
      ),
      bar: null,
    },
  ];

  const columns: Column<string>[] = [
    {
      id: 'pt',
      head: t('th_pt'),
      label: t('th_pt'),
      width: 'minmax(0,0.8fr)',
      cell: (r) => (
        <Link className={sp.refLink} to={spPaths.passport(r)} aria-label={`${t('open_p')} ${r}`}>
          <Ltr>{r}</Ltr>
        </Link>
      ),
    },
    {
      id: 'pg',
      head: t('th_pg'),
      label: t('th_pg'),
      width: 'minmax(0,1.6fr)',
      cell: (r) => (
        <div className={sp.progs}>
          {buildPassport(data, r, scope).enrolments.map((e) => (
            <span key={`${e.programId}-${e.cohort}`} className={sp.pl}>
              {names.programById(e.programId)} <span className={sp.co}>{names.cohort(e.cohort)}</span>
            </span>
          ))}
        </div>
      ),
    },
    {
      id: 'ev',
      head: t('th_ev'),
      label: t('th_ev'),
      width: 'minmax(0,1.1fr)',
      cell: (r) => {
        const p = buildPassport(data, r, scope);
        return (
          <>
            <EvidenceBadge status={p.status} />
            <small className={sp.sub}>{t('slots', { a: p.pairCount, b: p.slotCount })}</small>
          </>
        );
      },
    },
    {
      id: 'sk',
      head: t('th_sk2'),
      label: t('th_sk2'),
      width: 'minmax(0,0.8fr)',
      cell: (r) => {
        const n = buildPassport(data, r, scope).skillsWithAnyScore.length;
        return n ? (
          <>
            <span className={sp.num}>{n}</span> {t(n === 1 ? 'sk1' : 'of_sk')}
          </>
        ) : (
          <MissingCell />
        );
      },
    },
    {
      id: 'ra',
      head: t('th_ra'),
      label: t('th_ra'),
      width: 'minmax(0,0.7fr)',
      cell: (r) => <span className={sp.num}>{buildPassport(data, r, scope).recorded.length}</span>,
    },
    {
      id: 'la',
      head: t('th_la'),
      label: t('th_la'),
      width: 'minmax(0,0.8fr)',
      cell: (r) => <IsoDate d={buildPassport(data, r, scope).latestRecordedDate} />,
    },
    {
      id: 'ac',
      head: <span className={sp.sr}>{t('th_ac')}</span>,
      label: t('th_ac'),
      width: 'minmax(150px,0.9fr)',
      cell: (r) => (
        <Link
          className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
          to={spPaths.passport(r)}
          aria-label={`${t('open_p')} ${r}`}
        >
          {t('open_p')}
          <TIcon name={lang === 'ar' ? 'chev' : 'chevr'} />
        </Link>
      ),
    },
  ];

  return (
    <div className={sp.wrap}>
      <div className={sp.kp} role="list">
        {kpis.map((k) => (
          <div key={k.label} className={`${tstyles.card} ${sp.kpi}`} role="listitem">
            <span className={sp.ki}>
              <TIcon name={k.icon} />
            </span>
            <div className={sp.kb}>
              <div className={sp.kl}>{k.label}</div>
              <div className={`${sp.kv} ${sp.num}`}>{k.value}</div>
              <div className={sp.ks}>{k.sub}</div>
              {k.bar !== null ? (
                <div className={sp.kbar} role="img" aria-label={t('kpi_pct', { label: k.label, n: k.bar })}>
                  <i style={cssVars({ '--v': `${k.bar}%` })} />
                </div>
              ) : null}
            </div>
          </div>
        ))}
      </div>

      <section className={`${tstyles.card} ${an.fb}`} aria-label={t('f_l')}>
        <div className={an.fr} role="search">
          <div className={`${an.f} ${an.grow}`}>
            <label className={an.lb} htmlFor="sp-q">
              {t('f_q')}
            </label>
            <div className={tstyles.qFld}>
              <TIcon name="search" />
              <input
                id="sp-q"
                ref={searchRef}
                type="search"
                autoComplete="off"
                placeholder={t('sp_ph')}
                value={filters.q}
                onChange={(e) => update({ q: e.target.value })}
              />
              {filters.q ? (
                <button
                  type="button"
                  className={tstyles.clr}
                  aria-label={t('f_clr')}
                  onClick={() => {
                    update({ q: '' });
                    searchRef.current?.focus();
                  }}
                >
                  <TIcon name="close" />
                </button>
              ) : null}
            </div>
          </div>
          <Sel
            id="sp-prog"
            label={t('f_prog')}
            value={filters.prog}
            onChange={(v) => update({ prog: v, coh: 'all' })}
            options={[
              ['all', t('a_prog')],
              ...programIds.map((p): [string, string] => [p.id, names.programById(p.id)]),
            ]}
          />
          <Sel
            id="sp-coh"
            label={t('f_coh')}
            value={filters.coh}
            onChange={(v) => update({ coh: v })}
            options={[['all', t('a_coh')], ...cohorts.map((c): [string, string] => [c, names.cohort(c)])]}
          />
          <Sel
            id="sp-skill"
            label={t('f_sk')}
            value={filters.skill}
            onChange={(v) => update({ skill: v })}
            options={[['all', t('a_sk')], ...skills.map((k): [string, string] => [k, names.skill(k)])]}
          />
          <Sel
            id="sp-ev"
            label={t('f_ev')}
            value={filters.ev}
            onChange={(v) => update({ ev: v })}
            options={[
              ['all', t('a_ev')],
              ['available', t('ev_available')],
              ['partial', t('ev_partial')],
              ['unavailable', t('ev_unavailable')],
            ]}
          />
          <div className={an.push}>
            <button
              type="button"
              className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
              disabled={!hasFilters(filters)}
              onClick={reset}
            >
              <TIcon name="retry" />
              {t('f_reset')}
            </button>
          </div>
        </div>
        <div className={sp.summary}>
          <span role="status">
            <b className={sp.num}>{list.length}</b> {t('of_n', { n: everyone.length })}
          </span>
          {chips.map(([k, label]) => (
            <span key={k} className={sp.chipRow}>
              {label}
              <button
                type="button"
                aria-label={`${t('f_rm')}: ${label}`}
                onClick={() => update({ [k]: '', ...(k === 'prog' ? { coh: '' } : {}) })}
              >
                <TIcon name="close" />
              </button>
            </span>
          ))}
          <span className={sp.grow}>
            <TIcon name="info" /> {t('f_note')}
          </span>
        </div>
      </section>

      {list.length ? (
        <section className={tstyles.card} style={{ padding: 18 }} aria-labelledby="sp-h-dir">
          <div className={an.ct}>
            <div>
              <h2 id="sp-h-dir">{t('dir_t')}</h2>
              <p>{t('dir_s')}</p>
            </div>
          </div>
          <div className={sp.leg} role="note">
            <b>{t('lg_t')}</b>
            <span>
              <EvidenceBadge status="available" />
              {t('lg_a')}
            </span>
            <span>
              <EvidenceBadge status="partial" />
              {t('lg_p')}
            </span>
            <span>
              <EvidenceBadge status="unavailable" />
              {t('lg_u')}
            </span>
          </div>
          <ResponsiveTable caption={t('dir_t')} columns={columns} rows={rows} rowKey={(r) => r} />
          <Pagination
            page={cur}
            pages={pages}
            from={from + 1}
            to={Math.min(list.length, from + PAGE_SIZE)}
            total={list.length}
            onPage={setPage}
          />
        </section>
      ) : (
        <StateBox kind="nd" title={t('st_nr_t')} body={t('st_nr_s')} action="reset" onAction={reset} />
      )}
    </div>
  );
}
