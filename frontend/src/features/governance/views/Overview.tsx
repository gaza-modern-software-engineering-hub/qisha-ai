import { Link } from 'react-router';
import { useGov } from '../context';
import { BDEP, DSET, EVENTS, FIND, KDK, ODEC, PCAT, RETN, RVQ, STK } from '../fixtures/data';
import { AREAS, KIND_DESC, STATUS_DESC, STATUS_LABEL } from '../fixtures/vocab';
import { openReviewItems, pct0 } from '../model';
import { gvPath } from '../paths';
import { Bd, GIcon, KindChip, Kpis, Mini, Open, Section, SimChip, StatusChip, g } from '../ui';

const DEP_IDS = ['OD-02', 'OD-04', 'OD-06', 'BD-01', 'BD-02', 'BD-06'];

export function OverviewView() {
  const { t, tx, lang, stats, state, partial } = useGov();
  const open = openReviewItems(state.dec);
  const needAttention = FIND.filter((f) => f.st === 'attention').length;
  const simCount = Object.keys(state.dec).length;
  const dep = [...ODEC, ...BDEP].filter((d) => DEP_IDS.includes(d[0]));
  const recent = [...EVENTS].sort((a, b) => (a.ts < b.ts ? 1 : -1)).slice(0, 5);
  const paired = pct0(stats.pairs, stats.enrolments);

  return (
    <div className={g.wrap}>
      <Kpis
        items={[
          { icon: 'layers', label: t('k_ar'), value: <Bd>{AREAS.length}</Bd>, sub: t('k_ar_s') },
          { icon: 'db', label: t('k_ds'), value: <Bd>{DSET.length}</Bd>, sub: t('k_ds_s') },
          {
            icon: 'flag',
            label: t('k_q'),
            value: <Bd>{open.length}</Bd>,
            sub: t('k_q_s', { n: RVQ.length }),
          },
          { icon: 'check2', label: t('k_od'), value: <Bd>{ODEC.length}</Bd>, sub: t('k_od_s') },
          { icon: 'history', label: t('k_ev'), value: <Bd>{EVENTS.length}</Bd>, sub: t('k_ev_s') },
        ]}
      />

      <Section id="areas" title={t('ar_t')} sub={t('ar_s')}>
        <div className={g.areas}>
          {AREAS.map((a) => (
            <article key={a.v} className={g.area} aria-labelledby={`gv-a-${a.v}`}>
              <div className={g.ah}>
                <span className={g.ci}>
                  <GIcon name={a.ic} />
                </span>
                <StatusChip k={a.st} />
              </div>
              <h3 id={`gv-a-${a.v}`}>{tx(a.nm)}</h3>
              <p>{tx(a.ds)}</p>
              <div className={g.ks}>
                {a.kd.map((k) => (
                  <KindChip key={k} k={k} />
                ))}
              </div>
              <div className={g.af}>
                <Link className={g.lk} to={gvPath(a.v)}>
                  {t('c_open')}
                  <span className={g.sr}> — {tx(a.nm)}</span>
                </Link>
              </div>
            </article>
          ))}
        </div>
      </Section>

      <div className={`${g.g2} ${g.p4}`}>
        <Section id="dq" title={t('p_dq')}>
          <Mini
            items={[
              {
                label: t('o_pair'),
                value: partial ? t('nrec') : (paired ?? t('nrec')),
                sub: t('o_of', { n: stats.enrolments }),
              },
              { label: t('o_att'), value: <Bd>{needAttention}</Bd>, sub: t('o_find', { n: FIND.length }) },
            ]}
          />
          <p className={`${g.p} ${g.mut}`}>{t('o_dq')}</p>
          <Link className={g.lk} to={gvPath('data')}>
            {t('c_open')}
            <span className={g.sr}> — {t('p_dq')}</span>
          </Link>
        </Section>
        <Section id="pv" title={t('p_pv')}>
          <Mini
            items={[
              { label: t('o_cat'), value: <Bd>{PCAT.length}</Bd>, sub: t('o_prop') },
              { label: t('o_ret'), value: <Bd>{RETN.length}</Bd>, sub: t('rt_pa') },
              { label: t('o_map'), value: t('o_nc') },
            ]}
          />
          <p className={`${g.p} ${g.mut}`}>{t('o_pv')}</p>
          <Link className={g.lk} to={gvPath('privacy')}>
            {t('c_open')}
            <span className={g.sr}> — {t('p_pv')}</span>
          </Link>
        </Section>
        <Section id="ho" title={t('p_ho')}>
          <Mini
            items={[
              { label: t('o_q'), value: <Bd>{open.length}</Bd>, sub: t('o_of', { n: RVQ.length }) },
              { label: t('o_dc'), value: <Bd>{simCount}</Bd>, sub: t('o_tmp') },
              { label: t('o_own'), value: t('o_na'), sub: t('o_tba') },
            ]}
          />
          <p className={`${g.p} ${g.mut}`}>{t('o_ho')}</p>
          <Link className={g.lk} to={gvPath('policy')}>
            {t('c_open')}
            <span className={g.sr}> — {t('p_ho')}</span>
          </Link>
        </Section>
        <Section id="mg" title={t('p_mg')}>
          <Mini
            items={[
              { label: t('o_mc'), value: t('o_nc'), sub: t('o_ph') },
              { label: t('o_vl'), value: t('o_nc') },
              { label: t('o_dp'), value: t('o_un') },
            ]}
          />
          <p className={`${g.p} ${g.mut}`}>{t('o_mg')}</p>
          <Link className={g.lk} to={gvPath('model')}>
            {t('c_open')}
            <span className={g.sr}> — {t('p_mg')}</span>
          </Link>
        </Section>
      </div>

      <div className={g.g2}>
        <Section
          id="queue"
          title={t('q_t')}
          sub={t('q_s')}
          right={
            <Link className={g.lk} to={gvPath('policy')}>
              {t('q_all')}
            </Link>
          }
        >
          <ul className={g.ul}>
            {open.slice(0, 5).map((r) => (
              <li key={r.id}>
                <div>
                  <Open type="rv" id={r.id}>
                    <Bd>{r.id}</Bd> {tx(r.ti)}
                  </Open>
                </div>
                <StatusChip k={r.st} />
              </li>
            ))}
          </ul>
        </Section>
        <Section id="deps" title={t('d_t')} sub={t('d_s')}>
          <ul className={g.ul}>
            {dep.map((d) => (
              <li key={d[0]}>
                <div>
                  <Bd>{d[0]}</Bd> {lang === 'ar' ? d[2] : d[1]}
                </div>
                <StatusChip k={d[0].startsWith('OD') ? 'pending' : 'unavailable'} />
              </li>
            ))}
          </ul>
        </Section>
      </div>

      <Section
        id="recent"
        title={t('r_t')}
        sub={t('r_s')}
        right={
          <Link className={g.lk} to={gvPath('audit')}>
            {t('r_all')}
          </Link>
        }
      >
        <ul className={g.ul}>
          {recent.map((e) => (
            <li key={e.id}>
              <div>
                <Open type="ev" id={e.id}>
                  <Bd>{e.id}</Bd> {tx(e.ti)}
                </Open>
                <small>
                  <Bd>{e.ts.slice(0, 10)}</Bd> · <SimChip />
                </small>
              </div>
              <StatusChip k={e.st} />
            </li>
          ))}
        </ul>
      </Section>

      <Section id="legend" title={t('lg_t')} sub={t('lg_s')}>
        <h3 className={g.h4}>{t('lg_k')}</h3>
        <ul className={g.lg}>
          {KDK.map((k) => (
            <li key={k}>
              <KindChip k={k} />
              <span>{tx(KIND_DESC[k])}</span>
            </li>
          ))}
        </ul>
        <h3 className={g.h4}>{t('lg_st')}</h3>
        <ul className={g.lg}>
          {STK.map((k) => (
            <li key={k}>
              <StatusChip k={k} label={tx(STATUS_LABEL[k])} />
              <span>{tx(STATUS_DESC[k])}</span>
            </li>
          ))}
        </ul>
        <p className={`${g.p} ${g.mut}`}>{t('lg_n')}</p>
      </Section>
    </div>
  );
}
