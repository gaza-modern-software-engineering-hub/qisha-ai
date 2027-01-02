import { useGov } from '../context';
import { DSET, FIND, IMPS } from '../fixtures/data';
import { DATA_CATEGORY, UNIT } from '../fixtures/vocab';
import { REVIEW_STATES, filterDatasets, pct0 } from '../model';
import { StateBox } from '../shared';
import {
  Accordion,
  Bd,
  DataTable,
  FilterBar,
  Fr,
  KindChip,
  Kpis,
  Missing,
  Open,
  RestrictedChip,
  SearchField,
  Sel,
  Section,
  StatusChip,
  g,
  type Col,
} from '../ui';
import { STATUS_LABEL } from '../fixtures/vocab';
import type { DatasetRec, StatusKey } from '../types';

export function DataView() {
  const { t, tx, stats, comp, filters, setFilter, sim, restricted, partial, resetFilters } = useGov();
  const rows =
    sim === 'noresults'
      ? []
      : filterDatasets(
          filters,
          (d) => tx(d.nm),
          (d) => tx(DATA_CATEGORY[d.cat]!),
        );
  const needAttention = FIND.filter((f) => f.st === 'attention').length;
  const cols: Col<DatasetRec>[] = [
    {
      k: 'nm',
      name: t('c_ds'),
      th: t('c_ds'),
      s: (d) => tx(d.nm),
      v: (d) => (
        <Open type="ds" id={d.id}>
          <Bd>{d.id}</Bd> {tx(d.nm)}
        </Open>
      ),
    },
    {
      k: 'cat',
      name: t('c_cat'),
      th: t('c_cat'),
      s: (d) => tx(DATA_CATEGORY[d.cat]!),
      v: (d) => tx(DATA_CATEGORY[d.cat]!),
    },
    {
      k: 'n',
      name: t('c_rec'),
      th: t('c_rec'),
      nm: true,
      s: (d) => (restricted && d.id === 'DS-03' ? -1 : d.n),
      v: (d) =>
        restricted && d.id === 'DS-03' ? (
          <RestrictedChip />
        ) : (
          <>
            <Bd>{d.n}</Bd> <small>{tx(UNIT[d.unit]!)}</small>
          </>
        ),
    },
    {
      k: 'cmp',
      name: t('c_cmp'),
      th: t('c_cmp'),
      nm: true,
      s: (d) => {
        const c = comp[d.id];
        return c && !(restricted && d.id === 'DS-03') ? c[0] / c[1] : -1;
      },
      v: (d) => {
        const c = comp[d.id];
        if (restricted && d.id === 'DS-03') return <RestrictedChip />;
        if (!c) return <Missing />;
        return (
          <>
            <Fr a={c[0]} b={c[1]} /> <small>{pct0(c[0], c[1])}</small>
          </>
        );
      },
    },
    {
      k: 'src',
      name: t('c_src'),
      th: t('c_src'),
      s: (d) => (partial && (d.id === 'DS-03' || d.id === 'DS-06') ? '' : d.src.join(',')),
      v: (d) =>
        partial && (d.id === 'DS-03' || d.id === 'DS-06') ? (
          <Missing />
        ) : (
          d.src.map((s, i) => (
            <span key={s}>
              {i ? ', ' : ''}
              <Bd>{s}</Bd>
            </span>
          ))
        ),
    },
    { k: 'st', name: t('c_vs'), th: t('c_vs'), s: (d) => d.st, v: (d) => <StatusChip k={d.st} /> },
  ];
  return (
    <div className={g.wrap}>
      <Kpis
        items={[
          {
            icon: 'passport',
            label: t('dk_a'),
            value: <Bd>{stats.records}</Bd>,
            sub: t('dk_a_s', { n: stats.completedRecords }),
          },
          {
            icon: 'participants',
            label: t('dk_p'),
            value: restricted ? <RestrictedChip /> : <Bd>{stats.participants}</Bd>,
            sub: t('dk_p_s', { n: stats.enrolments }),
          },
          {
            icon: 'link',
            label: t('dk_c'),
            value: partial ? t('nrec') : <Bd>{pct0(stats.pairs, stats.enrolments) ?? t('nrec')}</Bd>,
            sub: partial ? undefined : t('dk_c_s', { a: stats.pairs, b: stats.enrolments }),
          },
          {
            icon: 'flag',
            label: t('dk_f'),
            value: <Bd>{needAttention}</Bd>,
            sub: t('dk_f_s', { n: FIND.length }),
          },
        ]}
      />

      <Section id="lens" needsData title={t('ln_t')} sub={t('ln_s')}>
        <div className={g.lens}>
          {(
            [
              ['ln_c', 'ln_c_s', 'available'],
              ['ln_v', 'ln_v_s', 'notconf'],
              ['ln_a', 'ln_a_s', 'unavailable'],
              ['ln_m', 'ln_m_s', 'notconf'],
            ] as const
          ).map(([a, b, k]) => (
            <div key={a} className={g.ln}>
              <h3>{t(a)}</h3>
              <StatusChip k={k} />
              <p>{t(b)}</p>
            </div>
          ))}
        </div>
      </Section>

      <Section id="inv" needsData title={t('iv_t')} sub={t('iv_s')}>
        <FilterBar count={rows.length} total={DSET.length}>
          <SearchField id="gv-q-ds" placeholder={t('f_dsq')} />
          <Sel
            id="gv-c-ds"
            label={t('f_cat')}
            value={filters.c ?? 'all'}
            onChange={(v) => setFilter('c', v)}
            options={[
              ['all', t('a_all')],
              ...Object.entries(DATA_CATEGORY).map(([k, v]) => [k, tx(v)] as [string, string]),
            ]}
          />
          <Sel
            id="gv-s-ds"
            label={t('f_st')}
            value={filters.s ?? 'all'}
            onChange={(v) => setFilter('s', v)}
            options={[
              ['all', t('a_all')],
              ...REVIEW_STATES.data.map((k: StatusKey) => [k, tx(STATUS_LABEL[k])] as [string, string]),
            ]}
          />
        </FilterBar>
        {rows.length ? (
          <DataTable
            id="ds"
            caption={t('iv_t')}
            cols={cols}
            rows={rows}
            size={5}
            def={{ k: 'nm', d: 1 }}
            rowKey={(d) => d.id}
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

      <div className={g.g2}>
        <Section id="miss" needsData title={t('ms_t')} sub={t('ms_s')}>
          <ul className={g.ul}>
            <li>
              <div>{t('ms_pre')}</div>
              <Fr a={stats.preCompleted} b={stats.enrolments} />
            </li>
            <li>
              <div>{t('ms_post')}</div>
              <Fr a={stats.postCompleted} b={stats.enrolments} />
            </li>
            <li>
              <div>{t('ms_pair')}</div>
              <Fr a={stats.pairs} b={stats.enrolments} />
            </li>
            <li>
              <div>{t('ms_sk')}</div>
              <Fr a={stats.slotsScored} b={stats.slots} />
            </li>
          </ul>
          <ul className={g.bl}>
            <li>{t('ms_1', { n: stats.awaitingPost })}</li>
            <li>{t('ms_2', { n: stats.withoutPre })}</li>
          </ul>
        </Section>
        <Section id="dup" needsData title={t('dp_t')} sub={t('dp_s')}>
          <ul className={g.ul}>
            <li>
              <div>
                {t('dp_1', {
                  a: IMPS.find((m) => m.id === 'IMP-04')?.flag ?? 0,
                  b: IMPS.find((m) => m.id === 'IMP-04')?.rows ?? 0,
                })}
                <small>{t('dp_1s', { n: stats.records })}</small>
              </div>
              <KindChip k="ill" />
            </li>
            {restricted ? null : (
              <li>
                <div>
                  {t('dp_2', { n: stats.multiEnrolled })}
                  <small>{t('dp_2s', { p: stats.participants, e: stats.enrolments })}</small>
                </div>
                <StatusChip k="na" label={t('c_nd')} />
              </li>
            )}
          </ul>
        </Section>
      </div>

      <Section id="imp" title={t('im_t')} sub={t('im_s')}>
        <ul className={g.ul}>
          {IMPS.map((m) => (
            <li key={m.id}>
              <div>
                <Bd>{m.id}</Bd> {tx(m.tg)}
                <small>
                  {t('c_rw')} <Bd>{m.rows}</Bd> · {t('c_fg')} <Bd>{m.flag}</Bd> · <Bd>{m.dt}</Bd>
                </small>
              </div>
              <StatusChip k={m.st} />
            </li>
          ))}
        </ul>
      </Section>

      <Section id="find" title={t('fd_t')} sub={t('fd_s')}>
        {FIND.filter((f) => !(restricted && f.ds === 'DS-03')).map((f) => (
          <Accordion
            key={f.id}
            id={`find-${f.id}`}
            summary={
              <span className={g.at}>
                <Bd>{f.id}</Bd> {tx(f.ti)}
              </span>
            }
          >
            <p className={g.p}>{tx(f.de)}</p>
            <div className={g.row}>
              <StatusChip k={f.st} />
              <small>
                {t('fd_ds')}:{' '}
                <Open type="ds" id={f.ds}>
                  <Bd>{f.ds}</Bd>
                </Open>
              </small>
            </div>
          </Accordion>
        ))}
      </Section>
    </div>
  );
}
