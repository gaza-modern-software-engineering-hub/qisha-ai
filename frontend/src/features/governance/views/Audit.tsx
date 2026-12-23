import { useGov } from '../context';
import { ECAT, EVENTS, ROLES } from '../fixtures/data';
import { MODULE_NAME, STATUS_LABEL } from '../fixtures/vocab';
import { REVIEW_STATES, auditModules, auditMonths, filterEvents } from '../model';
import { StateBox } from '../shared';
import {
  Banner,
  Bd,
  DataTable,
  FilterBar,
  HBar,
  Kpis,
  Missing,
  Open,
  RestrictedChip,
  Section,
  SearchField,
  Sel,
  SimChip,
  StatusChip,
  g,
  type Col,
} from '../ui';
import type { AuditEvent } from '../types';

export function AuditView() {
  const { t, tx, lang, filters, setFilter, resetFilters, sim, restricted, partial } = useGov();
  const catName = (id: string) => {
    const c = ECAT.find((x) => x[0] === id);
    return c ? (lang === 'ar' ? c[2] : c[1]) : id;
  };
  const roleName = (id: string) => {
    const r = ROLES.find((x) => x.id === id);
    return r ? tx(r.nm) : id;
  };
  const rows =
    sim === 'noresults'
      ? []
      : filterEvents(
          filters,
          {
            title: (e) => tx(e.ti),
            cat: (e) => catName(e.cat),
            role: (e) => roleName(e.ar),
          },
          restricted,
        );
  const awaiting = EVENTS.filter((e) => e.st === 'pending' || e.st === 'review').length;
  const attention = EVENTS.filter((e) => e.st === 'attention').length;
  const byCat = ECAT.map((c) => [c[0], EVENTS.filter((e) => e.cat === c[0]).length] as const);
  const max = Math.max(1, ...byCat.map((x) => x[1]));

  const cols: Col<AuditEvent>[] = [
    {
      k: 'ts',
      name: t('c_ts'),
      th: t('c_ts'),
      s: (e) => e.ts,
      v: (e) => <Bd>{e.ts.replace('T', ' ').slice(0, 16)}</Bd>,
    },
    {
      k: 'ti',
      name: t('c_ea'),
      th: t('c_ea'),
      s: (e) => tx(e.ti),
      v: (e) => (
        <Open type="ev" id={e.id}>
          <Bd>{e.id}</Bd> {tx(e.ti)}
        </Open>
      ),
    },
    { k: 'cat', name: t('c_ec'), th: t('c_ec'), s: (e) => catName(e.cat), v: (e) => catName(e.cat) },
    {
      k: 'mod',
      name: t('c_md'),
      th: t('c_md'),
      s: (e) => e.mod,
      v: (e) => tx(MODULE_NAME[e.mod] ?? [e.mod, e.mod]),
    },
    {
      k: 'ac',
      name: t('c_ac'),
      th: t('c_ac'),
      s: (e) => (restricted || (partial && e.missingActor) ? '' : e.ac),
      v: (e) =>
        restricted ? (
          <RestrictedChip />
        ) : partial && e.missingActor ? (
          <Missing />
        ) : (
          <>
            <Bd>{e.ac}</Bd>
            <small>{roleName(e.ar)}</small>
          </>
        ),
    },
    { k: 'st', name: t('c_vs'), th: t('c_vs'), s: (e) => e.st, v: (e) => <StatusChip k={e.st} /> },
  ];

  return (
    <div className={g.wrap}>
      <Banner tone="warn" icon="history" title={t('au_nc_t')}>
        {t('au_nc_s')}
      </Banner>
      <Kpis
        items={[
          { icon: 'history', label: t('k_ev'), value: <Bd>{EVENTS.length}</Bd>, sub: t('k_ev_s') },
          { icon: 'layers', label: t('au_k2'), value: <Bd>{ECAT.length}</Bd>, sub: t('au_k2s') },
          { icon: 'clock', label: t('au_k3'), value: <Bd>{awaiting}</Bd>, sub: t('au_k3s') },
          { icon: 'flag', label: t('au_k4'), value: <Bd>{attention}</Bd>, sub: t('au_k4s') },
        ]}
      />
      <Section id="cats" needsData title={t('au_c')} sub={t('au_cs')}>
        {byCat.map(([id, n]) => (
          <HBar key={id} label={catName(id)} pct={(n / max) * 100} value={n} />
        ))}
      </Section>
      <Section id="log" needsData title={t('au_t')} sub={t('au_s')} right={<SimChip />}>
        <FilterBar count={rows.length} total={EVENTS.length}>
          <SearchField id="gv-q-au" placeholder={t('f_aq')} />
          <Sel
            id="gv-c-au"
            label={t('f_ec')}
            value={filters.c ?? 'all'}
            onChange={(v) => setFilter('c', v)}
            options={[
              ['all', t('a_all')],
              ...ECAT.map((c) => [c[0], lang === 'ar' ? c[2] : c[1]] as [string, string]),
            ]}
          />
          <Sel
            id="gv-m-au"
            label={t('f_md')}
            value={filters.m ?? 'all'}
            onChange={(v) => setFilter('m', v)}
            options={[
              ['all', t('a_all')],
              ...auditModules().map((m) => [m, tx(MODULE_NAME[m] ?? [m, m])] as [string, string]),
            ]}
          />
          <Sel
            id="gv-s-au"
            label={t('f_rs')}
            value={filters.s ?? 'all'}
            onChange={(v) => setFilter('s', v)}
            options={[
              ['all', t('a_all')],
              ...REVIEW_STATES.audit.map((k) => [k, tx(STATUS_LABEL[k])] as [string, string]),
            ]}
          />
          <Sel
            id="gv-p-au"
            label={t('f_pd')}
            value={filters.p ?? 'all'}
            onChange={(v) => setFilter('p', v)}
            options={[['all', t('a_allm')], ...auditMonths().map((m) => [m, m] as [string, string])]}
          />
        </FilterBar>
        {rows.length ? (
          <DataTable
            id="au"
            caption={t('au_t')}
            cols={cols}
            rows={rows}
            size={8}
            def={{ k: 'ts', d: -1 }}
            rowKey={(e) => e.id}
          />
        ) : (
          <StateBox
            kind="nd"
            title={t('st_nr_t')}
            body={t('st_nr_s')}
            action="reset"
            onAction={resetFilters}
          />
        )}
      </Section>
    </div>
  );
}
