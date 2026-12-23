import { useState } from 'react';
import { useGov } from '../context';
import { DSR, ODEC, PCAT, PREV, PRIN, PSTEPS, RETD, RETN, SENS } from '../fixtures/data';
import { PI_LABEL, SIM_REFERENCES } from '../fixtures/vocab';
import { filterCategories } from '../model';
import { StateBox } from '../shared';
import {
  Banner,
  Bd,
  DataTable,
  FilterBar,
  GIcon,
  Missing,
  Open,
  Section,
  SearchField,
  SensChip,
  Sel,
  SimChip,
  Steps,
  StatusChip,
  g,
  tstyles,
  type Col,
} from '../ui';
import type { PrivacyCategory } from '../types';

export function PrivacyView() {
  const { t, tx, filters, setFilter, resetFilters, sim, restricted, partial, state, dispatch, say } =
    useGov();
  const rows =
    sim === 'noresults'
      ? []
      : filterCategories(
          filters,
          (c) => tx(c.nm),
          (c) => tx(c.ex),
        );
  const cols: Col<PrivacyCategory>[] = [
    {
      k: 'nm',
      name: t('c_pcat'),
      th: t('c_pcat'),
      s: (c) => tx(c.nm),
      v: (c) => (
        <Open type="pc" id={c.id}>
          <Bd>{c.id}</Bd> {tx(c.nm)}
        </Open>
      ),
    },
    { k: 'ex', name: t('pc_ex'), th: t('pc_ex'), s: (c) => tx(c.ex), v: (c) => tx(c.ex) },
    {
      k: 'sens',
      name: t('c_sens'),
      th: t('c_sens'),
      s: (c) => (partial && c.id === 'PC-03' ? '~' : (c.sens ?? '~')),
      v: (c) => (partial && c.id === 'PC-03' ? <Missing /> : <SensChip k={c.sens} />),
    },
    { k: 'pi', name: t('c_pi'), th: t('c_pi'), s: (c) => c.pi, v: (c) => tx(PI_LABEL[c.pi]) },
    { k: 'st', name: t('c_st'), th: t('c_st'), s: (c) => c.st, v: (c) => <StatusChip k={c.st} /> },
  ];

  const [reqType, setReqType] = useState<string>(DSR[0]!.id);
  const [reqRef, setReqRef] = useState<string>(SIM_REFERENCES[0]);
  const catName = (id: string) => {
    const c = PCAT.find((x) => x.id === id);
    return c ? tx(c.nm) : id;
  };

  return (
    <div className={g.wrap}>
      <Banner tone="warn" icon="shield" title={t('pv_nc_t')}>
        {t('pv_nc_s')}
      </Banner>

      <Section id="cat" needsData title={t('pc_t')} sub={t('pc_s')}>
        <FilterBar count={rows.length} total={PCAT.length}>
          <SearchField id="gv-q-pc" placeholder={t('f_pcq')} />
          <Sel
            id="gv-sn-pc"
            label={t('f_sn')}
            value={filters.sn ?? 'all'}
            onChange={(v) => setFilter('sn', v)}
            options={[
              ['all', t('a_all')],
              ...(Object.keys(SENS) as (keyof typeof SENS)[]).map(
                (k) => [k, tx(SENS[k])] as [string, string],
              ),
              ['none', t('sn_none')],
            ]}
          />
        </FilterBar>
        {rows.length ? (
          <DataTable
            id="pc"
            caption={t('pc_t')}
            cols={cols}
            rows={rows}
            size={7}
            def={{ k: 'nm', d: 1 }}
            rowKey={(c) => c.id}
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
        <p className={`${g.p} ${g.mut}`}>{t('pc_dep')}</p>
      </Section>

      <Section id="pi" title={t('pi_t')} sub={t('pi_s')}>
        <div className={g.g3}>
          {(
            [
              ['pi_a', ['pi_a1', 'pi_a2', 'pi_a3'], 'eye'],
              ['pi_b', ['pi_b1', 'pi_b2', 'pi_b3'], 'slash'],
              ['pi_c', ['pi_c1', 'pi_c2', 'pi_c3'], 'user'],
            ] as const
          ).map(([h, items, ic]) => (
            <div key={h} className={g.col}>
              <h3>
                <GIcon name={ic} />
                {t(h)}
              </h3>
              <ul className={g.bl}>
                {items.map((k) => (
                  <li key={k}>{t(k)}</li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <p className={g.p}>{t('pi_n')}</p>
      </Section>

      <Section id="prin" title={t('pr_t')} sub={t('pr_s')}>
        <div className={g.pgrid}>
          {PRIN.map((p, i) => (
            <div key={i} className={g.pr}>
              <span className={g.sn} aria-hidden="true">
                {i + 1}
              </span>
              <div>
                <h3>{tx(p[0])}</h3>
                <p>{tx(p[1])}</p>
              </div>
            </div>
          ))}
        </div>
      </Section>

      <Section
        id="ret"
        needsData
        title={t('rt_t')}
        sub={t('rt_s')}
        right={
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.gh} ${tstyles.sm}`}
            onClick={() => {
              dispatch({ type: 'retReset' });
              say(t('ret_rs'));
            }}
          >
            {t('rt_rs')}
          </button>
        }
      >
        <div className={g.rt}>
          {RETN.map((r) => (
            <div key={r.id} className={g.rtr}>
              <div>
                <b>{catName(r.c)}</b>
                <small>
                  <Bd>{r.id}</Bd> · {t('rt_il')}
                </small>
              </div>
              <div className={g.rtc}>
                <Sel
                  id={`gv-rt-${r.id}`}
                  ariaLabel={t('rt_per', { x: catName(r.c) })}
                  value={String(state.ret[r.id] ?? RETD[r.id])}
                  disabled={restricted}
                  onChange={(v) => {
                    dispatch({ type: 'ret', id: r.id, v: Number(v) });
                    say(t('ret_ch', { x: catName(r.c) }));
                  }}
                  options={r.opt.map((n) => [String(n), t('rt_m', { n })] as [string, string])}
                />
                <StatusChip k="pending" label={t('rt_pa')} />
              </div>
            </div>
          ))}
        </div>
        <p className={`${g.p} ${g.mut}`}>{t('rt_n')}</p>
      </Section>

      <Section id="dsr" title={t('wf_t')} sub={t('wf_s')}>
        <Steps items={PSTEPS} />
        <h3 className={g.h4}>{t('wf_try')}</h3>
        <div className={g.form}>
          <Sel
            id="gv-rq-type"
            label={t('wf_type')}
            value={reqType}
            onChange={setReqType}
            options={DSR.map((d) => [d.id, tx(d.nm)] as [string, string])}
          />
          <Sel
            id="gv-rq-ref"
            label={t('wf_ref')}
            value={reqRef}
            onChange={setReqRef}
            options={SIM_REFERENCES.map((x) => [x, x] as [string, string])}
          />
          <div className={g.f}>
            <button
              type="button"
              className={`${tstyles.bt} ${tstyles.pr}`}
              onClick={() => {
                dispatch({ type: 'req', t: reqType, p: reqRef });
                say(t('sr_ok', { id: `SR-${String(state.sreq.length + 1).padStart(3, '0')}` }));
              }}
            >
              <GIcon name="plus" />
              {t('wf_go')}
            </button>
          </div>
        </div>
        <h3 className={g.h4}>{t('sr_h')}</h3>
        {state.sreq.length ? (
          <ul className={g.ul}>
            {state.sreq.map((r) => (
              <li key={r.id}>
                <div>
                  <Bd>{r.id}</Bd> {tx(DSR.find((d) => d.id === r.t)?.nm ?? [r.t, r.t])} · <Bd>{r.p}</Bd>
                </div>
                <SimChip sim />
              </li>
            ))}
          </ul>
        ) : (
          <p className={`${g.p} ${g.mut}`}>{t('wf_none')}</p>
        )}
        <div className={g.g2}>
          <div className={g.col}>
            <h3>{t('rq_1')}</h3>
            <p className={g.p}>{t('rq_1b')}</p>
          </div>
          <div className={g.col}>
            <h3>{t('rq_2')}</h3>
            <p className={g.p}>{t('rq_2b')}</p>
          </div>
        </div>
      </Section>

      <Section id="iso" title={t('is_t')} sub={t('is_s')}>
        <div className={g.iso} role="group" aria-label={t('is_al')}>
          <div className={g.ib}>
            <GIcon name="building" />
            <b>{t('is_a')}</b>
            <span>{t('is_ad')}</span>
          </div>
          <span className={g.ix} aria-hidden="true">
            <GIcon name="slash" />
          </span>
          <div className={g.ib}>
            <GIcon name="building" />
            <b>{t('is_b')}</b>
            <span>{t('is_bd')}</span>
          </div>
        </div>
        <p className={g.p}>{t('is_n')}</p>
      </Section>

      <div className={g.g2}>
        <Section id="pvr" title={t('pv_t')}>
          <ul className={g.ul}>
            {PREV.map((p) => (
              <li key={p.id}>
                <div>
                  <Bd>{p.id}</Bd> {tx(p.ti)}
                </div>
                <StatusChip k={p.st} />
              </li>
            ))}
          </ul>
        </Section>
        <Section id="pd" title={t('pd_t')} sub={t('pd_s')}>
          <ul className={g.ul}>
            {ODEC.slice(0, 5).map((o) => (
              <li key={o[0]}>
                <div>
                  <Bd>{o[0]}</Bd> {tx([o[1], o[2]])}
                </div>
                <StatusChip k="pending" />
              </li>
            ))}
          </ul>
        </Section>
      </div>
    </div>
  );
}
