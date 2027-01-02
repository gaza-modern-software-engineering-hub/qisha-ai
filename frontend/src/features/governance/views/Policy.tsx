import { useGov } from '../context';
import { BDEP, ODEC, PCATS, POLS, RVQ } from '../fixtures/data';
import { HUMAN_WORKFLOW, STATUS_LABEL } from '../fixtures/vocab';
import { REVIEW_STATES, filterPolicies, openReviewItems } from '../model';
import { StateBox } from '../shared';
import {
  Banner,
  Bd,
  DataTable,
  DecisionChip,
  FilterBar,
  Kpis,
  Open,
  Section,
  SearchField,
  Sel,
  Seg,
  StatusChip,
  Steps,
  ReviewButtons,
  g,
  tstyles,
  GIcon,
  type Col,
} from '../ui';
import type { PolicyRec } from '../types';

export function PolicyView() {
  const { t, tx, filters, setFilter, resetFilters, sim, state, dispatch, setAsk, say } = useGov();
  const rows =
    sim === 'noresults'
      ? []
      : filterPolicies(
          filters,
          (p) => tx(p.nm),
          (p) => tx(PCATS[p.cat]!),
        );
  const open = openReviewItems(state.dec);
  const simCount = Object.keys(state.dec).length;
  const qf = filters.rq === 'done' ? 'done' : 'open';
  const queue = RVQ.filter((r) => (qf === 'open' ? !state.dec[r.id] : !!state.dec[r.id]));
  const rvOf = (policyId: string) => RVQ.find((r) => r.ref === policyId);

  const cols: Col<PolicyRec>[] = [
    {
      k: 'nm',
      name: t('c_pol'),
      th: t('c_pol'),
      s: (p) => tx(p.nm),
      v: (p) => (
        <Open type="pol" id={p.id}>
          <Bd>{p.id}</Bd> {tx(p.nm)}
        </Open>
      ),
    },
    { k: 'cat', name: t('c_cat'), th: t('c_cat'), s: (p) => tx(PCATS[p.cat]!), v: (p) => tx(PCATS[p.cat]!) },
    {
      k: 'ver',
      name: t('c_ver'),
      th: t('c_ver'),
      s: () => '',
      v: () => <small>{t('c_dr')}</small>,
    },
    {
      k: 'own',
      name: t('c_own'),
      th: t('c_own'),
      s: () => '',
      v: () => <span className={g.mut}>{t('c_tba')}</span>,
    },
    {
      k: 'st',
      name: t('c_st'),
      th: t('c_st'),
      s: (p) => p.st,
      v: (p) => {
        const rv = rvOf(p.id);
        const d = rv ? state.dec[rv.id] : undefined;
        return (
          <>
            <StatusChip k={p.st} />
            {d && rv ? (
              <small>
                <DecisionChip id={rv.id} />
              </small>
            ) : null}
          </>
        );
      },
    },
  ];

  return (
    <div className={g.wrap}>
      <Banner tone="warn" icon="doc" title={t('po_nc_t')}>
        {t('po_nc_s')}
      </Banner>
      <Kpis
        items={[
          { icon: 'doc', label: t('po_k1'), value: <Bd>{POLS.length}</Bd>, sub: t('po_k1s') },
          { icon: 'user', label: t('po_k2'), value: t('o_na'), sub: t('po_k2s') },
          {
            icon: 'flag',
            label: t('k_q'),
            value: <Bd>{open.length}</Bd>,
            sub: t('k_q_s', { n: RVQ.length }),
          },
          { icon: 'check2', label: t('k_od'), value: <Bd>{ODEC.length}</Bd>, sub: t('k_od_s') },
        ]}
      />

      <Section id="pol" needsData title={t('pi2_t')} sub={t('pi2_s')}>
        <FilterBar count={rows.length} total={POLS.length}>
          <SearchField id="gv-q-po" placeholder={t('f_poq')} />
          <Sel
            id="gv-c-po"
            label={t('f_cat')}
            value={filters.c ?? 'all'}
            onChange={(v) => setFilter('c', v)}
            options={[
              ['all', t('a_all')],
              ...Object.entries(PCATS).map(([k, v]) => [k, tx(v)] as [string, string]),
            ]}
          />
          <Sel
            id="gv-s-po"
            label={t('f_st')}
            value={filters.s ?? 'all'}
            onChange={(v) => setFilter('s', v)}
            options={[
              ['all', t('a_all')],
              ...REVIEW_STATES.policy.map((k) => [k, tx(STATUS_LABEL[k])] as [string, string]),
            ]}
          />
        </FilterBar>
        {rows.length ? (
          <DataTable
            id="pol"
            caption={t('pi2_t')}
            cols={cols}
            rows={rows}
            size={7}
            def={{ k: 'nm', d: 1 }}
            rowKey={(p) => p.id}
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

      <Section
        id="queue"
        needsData
        title={t('rq_t')}
        sub={t('rq_s2')}
        hl={sim === 'pending'}
        right={
          simCount ? (
            <button
              type="button"
              className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
              onClick={() => {
                dispatch({ type: 'clearDec' });
                say(t('rv_cl'));
              }}
            >
              {t('rq_rs')}
            </button>
          ) : null
        }
      >
        {sim === 'pending' ? (
          <Banner tone="warn" icon="clock" title={t('b_pen_t', { n: open.length })}>
            {t('b_pen_s')}
          </Banner>
        ) : null}
        <Seg
          label={t('rq_f')}
          value={qf}
          onChange={(v) => setFilter('rq', v === 'open' ? '' : v)}
          options={[
            ['open', `${t('rq_o')} (${open.length})`],
            ['done', `${t('rq_d')} (${simCount})`],
          ]}
        />
        {queue.length ? (
          <ul className={g.rvl}>
            {queue.map((r) => (
              <li
                key={r.id}
                id={`gv-i-${r.id}`}
                tabIndex={-1}
                className={`${g.rvi} ${state.dec[r.id] ? g.done : ''}`}
              >
                <div className={g.rvh}>
                  <div>
                    <Open type="rv" id={r.id}>
                      <Bd>{r.id}</Bd> {tx(r.ti)}
                    </Open>
                    <small>
                      {t('rv_ref')}: <Bd>{r.ref}</Bd>
                    </small>
                  </div>
                  <StatusChip k={r.st} />
                </div>
                <ReviewButtons id={r.id} title={tx(r.ti)} onAsk={(kind, id) => setAsk({ kind, id })} />
              </li>
            ))}
          </ul>
        ) : (
          <StateBox kind="nd" title={t('em_t')} body={qf === 'open' ? t('rq_none_open') : t('wf_none')} />
        )}
        <p className={`${g.p} ${g.mut}`}>{t('rv_sim')}</p>
      </Section>

      <Section id="hw" title={t('hw_t')} sub={t('hw_s')}>
        <Steps items={HUMAN_WORKFLOW} />
      </Section>

      <div className={g.g2}>
        <Section id="od" title={t('od_t')} sub={t('od_s')}>
          <ul className={g.ul}>
            {ODEC.map((o) => (
              <li key={o[0]}>
                <div>
                  <GIcon name="flag" /> <Bd>{o[0]}</Bd> {tx([o[1], o[2]])}
                </div>
                <StatusChip k="pending" />
              </li>
            ))}
          </ul>
        </Section>
        <Section id="bd" title={t('bd_t')} sub={t('bd_s')}>
          <ul className={g.ul}>
            {BDEP.map((o) => (
              <li key={o[0]}>
                <div>
                  <Bd>{o[0]}</Bd> {tx([o[1], o[2]])}
                </div>
                <StatusChip k="unavailable" />
              </li>
            ))}
          </ul>
        </Section>
      </div>
    </div>
  );
}
