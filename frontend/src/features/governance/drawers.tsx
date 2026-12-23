import type { ReactNode } from 'react';
import { useGov } from './context';
import { FIND, IMPS, MFLD, PERM, ROLES, RETD, RETN, RVQ, SCOPES, PGRP } from './fixtures/data';
import { COMPLETENESS_BASIS, DATA_CATEGORY, LEVEL_DESC, MODULE_NAME, PI_LABEL, UNIT } from './fixtures/vocab';
import {
  DS_INDEX,
  EV_INDEX,
  MDL_INDEX,
  PC_INDEX,
  POL_INDEX,
  ROLE_INDEX,
  PERM_INDEX,
  RV_INDEX,
  levelOf,
  pct0,
  cellStatus,
} from './model';
import type { Drawer, Lang } from './types';
import {
  Bd,
  DList,
  Fr,
  GIcon,
  KindChip,
  LevelChip,
  Missing,
  RestrictedChip,
  ReviewButtons,
  SensChip,
  SimChip,
  StatusChip,
  g,
} from './ui';

const pick = (p: readonly [string, string], lang: Lang) => (lang === 'ar' ? p[1] : p[0]);

/** Heading and meta for a detail panel; null when the reference does not resolve. */
export function drawerHeading(
  type: Drawer['type'],
  id: string,
  lang: Lang,
): { title: string; meta: ReactNode } | null {
  switch (type) {
    case 'ds': {
      const d = DS_INDEX.map.get(id);
      return d
        ? {
            title: pick(d.nm, lang),
            meta: (
              <>
                <Bd>{d.id}</Bd>
                <StatusChip k={d.st} />
              </>
            ),
          }
        : null;
    }
    case 'pc': {
      const c = PC_INDEX.map.get(id);
      return c
        ? {
            title: pick(c.nm, lang),
            meta: (
              <>
                <Bd>{c.id}</Bd>
                <StatusChip k={c.st} />
              </>
            ),
          }
        : null;
    }
    case 'ev': {
      const e = EV_INDEX.map.get(id);
      return e
        ? {
            title: pick(e.ti, lang),
            meta: (
              <>
                <Bd>{e.id}</Bd>
                <SimChip />
              </>
            ),
          }
        : null;
    }
    case 'role': {
      const r = ROLE_INDEX.map.get(id);
      return r ? { title: pick(r.nm, lang), meta: <KindChip k="prop" /> } : null;
    }
    case 'perm': {
      const [p, r] = id.split('.');
      const pm = PERM_INDEX.map.get(p ?? '');
      const rl = ROLE_INDEX.map.get(r ?? '');
      return pm && rl
        ? { title: `${pick(pm.nm, lang)} — ${pick(rl.nm, lang)}`, meta: <KindChip k="prop" /> }
        : null;
    }
    case 'pol': {
      const p = POL_INDEX.map.get(id);
      return p
        ? {
            title: pick(p.nm, lang),
            meta: (
              <>
                <Bd>{p.id}</Bd>
                <StatusChip k={p.st} />
              </>
            ),
          }
        : null;
    }
    case 'rv': {
      const r = RV_INDEX.map.get(id);
      return r
        ? {
            title: pick(r.ti, lang),
            meta: (
              <>
                <Bd>{r.id}</Bd>
                <StatusChip k={r.st} />
              </>
            ),
          }
        : null;
    }
    case 'mdl': {
      const m = MDL_INDEX.map.get(id);
      return m
        ? {
            title: pick(m.nm, lang),
            meta: (
              <>
                <Bd>{m.id}</Bd>
                <KindChip k="unav" />
              </>
            ),
          }
        : null;
    }
  }
}

export function DrawerBody({ type, id }: Drawer) {
  switch (type) {
    case 'ds':
      return <DatasetBody id={id} />;
    case 'pc':
      return <CategoryBody id={id} />;
    case 'ev':
      return <EventBody id={id} />;
    case 'role':
      return <RoleBody id={id} />;
    case 'perm':
      return <PermBody id={id} />;
    case 'pol':
      return <PolicyBody id={id} />;
    case 'rv':
      return <ReviewBody id={id} />;
    case 'mdl':
      return <ModelBody id={id} />;
  }
}

function DatasetBody({ id }: { id: string }) {
  const { t, lang, tx, restricted, partial, comp } = useGov();
  const d = DS_INDEX.map.get(id);
  if (!d) return null;
  const c = comp[d.id];
  const basis = COMPLETENESS_BASIS[d.id];
  const finds = FIND.filter((f) => f.ds === d.id && !(restricted && d.id === 'DS-03'));
  const provMissing = partial && (d.id === 'DS-03' || d.id === 'DS-06');
  return (
    <>
      <p className={g.p}>{tx(d.ds)}</p>
      <DList
        rows={[
          [t('c_dcat'), tx(DATA_CATEGORY[d.cat]!)],
          [
            t('c_rec'),
            restricted && d.id === 'DS-03' ? (
              <RestrictedChip />
            ) : (
              <>
                <Bd>{d.n}</Bd> {tx(UNIT[d.unit]!)}
              </>
            ),
          ],
          [
            t('c_cmp'),
            restricted && d.id === 'DS-03' ? (
              <RestrictedChip key="rc" />
            ) : c ? (
              <>
                <Fr a={c[0]} b={c[1]} /> <Bd>{pct0(c[0], c[1])}</Bd>
                {basis ? <small>{tx(basis)}</small> : null}
              </>
            ) : (
              <>
                <Missing />
              </>
            ),
          ],
          [t('c_st'), <StatusChip key="s" k={d.st} />],
          [t('c_sensx'), <SensChip key="n" k={d.sens} />],
          [
            t('c_src'),
            provMissing ? (
              <Missing />
            ) : (
              d.src.map((s, i) => (
                <span key={s}>
                  {i ? ', ' : ''}
                  <Bd>{s}</Bd>
                </span>
              ))
            ),
          ],
          [
            t('c_cn'),
            d.cons.map((m, i) => (
              <span key={m}>
                {i ? ', ' : ''}
                {tx(MODULE_NAME[m] ?? [m, m])}
              </span>
            )),
          ],
        ]}
      />
      <h3 className={g.h4}>{t('dv_prov')}</h3>
      {provMissing ? (
        <p className={g.p}>
          <Missing />
        </p>
      ) : (
        <ol className={g.prov}>
          {d.src.map((s) => {
            const b = IMPS.find((x) => x.id === s);
            return (
              <li key={s}>
                <GIcon name="doc" />
                <div>
                  <Bd>{s}</Bd>
                  {b ? (
                    <small>{tx(b.tg)}</small>
                  ) : (
                    <small>
                      <Missing />
                    </small>
                  )}
                </div>
              </li>
            );
          })}
        </ol>
      )}
      <h3 className={g.h4}>{t('dv_fd')}</h3>
      {finds.length ? (
        <ul className={g.ul}>
          {finds.map((f) => (
            <li key={f.id}>
              <div>
                <Bd>{f.id}</Bd> {tx(f.ti)}
                <small>{tx(f.de)}</small>
              </div>
              <StatusChip k={f.st} />
            </li>
          ))}
        </ul>
      ) : restricted && d.id === 'DS-03' ? (
        <p className={g.p}>
          <RestrictedChip />
        </p>
      ) : (
        <p className={g.p}>{t('dv_nf')}</p>
      )}
      <p className={`${g.p} ${g.mut}`}>{t('dv_ro')}</p>
      <span hidden>{lang}</span>
    </>
  );
}

function CategoryBody({ id }: { id: string }) {
  const { t, tx, partial } = useGov();
  const c = PC_INDEX.map.get(id);
  if (!c) return null;
  const rets = RETN.filter((r) => r.c === c.id);
  const missing = partial && c.id === 'PC-03';
  return (
    <>
      <DList
        rows={[
          [t('pc_ex'), tx(c.ex)],
          [t('c_sensx'), missing ? <Missing key="m" /> : <SensChip key="s" k={c.sens} />],
          [t('c_pi'), tx(PI_LABEL[c.pi])],
          [t('c_st'), <StatusChip key="t" k={c.st} />],
        ]}
      />
      <p className={g.p}>{tx(c.nt)}</p>
      <p className={`${g.p} ${g.mut}`}>{t('pc_dep')}</p>
      {rets.length ? (
        <>
          <h3 className={g.h4}>{t('rt_t')}</h3>
          <ul className={g.ul}>
            {rets.map((r) => (
              <li key={r.id}>
                <div>
                  <Bd>{r.id}</Bd> · {t('rt_m', { n: RETD[r.id] ?? 0 })}
                  <small>{t('rt_il')}</small>
                </div>
                <StatusChip k="pending" label={t('rt_pa')} />
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </>
  );
}

function EventBody({ id }: { id: string }) {
  const { t, tx, restricted, partial, lang } = useGov();
  const e = EV_INDEX.map.get(id);
  if (!e) return null;
  const role = ROLE_INDEX.map.get(e.ar);
  return (
    <>
      <DList
        rows={[
          [t('c_ts'), <Bd key="t">{e.ts.replace('T', ' ').slice(0, 16)}</Bd>],
          [t('c_md'), tx(MODULE_NAME[e.mod] ?? [e.mod, e.mod])],
          [
            t('c_ac'),
            restricted ? (
              <RestrictedChip key="r" />
            ) : partial && e.missingActor ? (
              <Missing key="m" />
            ) : (
              <span key="a">
                <Bd>{e.ac}</Bd> {role ? `· ${tx(role.nm)}` : ''}
              </span>
            ),
          ],
          [t('c_tg'), <Bd key="g">{e.tg}</Bd>],
          [t('c_vs'), <StatusChip key="s" k={e.st} />],
        ]}
      />
      <p className={`${g.p} ${g.mut}`}>{t('ev_n')}</p>
      <span hidden>{lang}</span>
    </>
  );
}

function RoleBody({ id }: { id: string }) {
  const { t, tx, restricted } = useGov();
  const r = ROLE_INDEX.map.get(id);
  if (!r) return null;
  const i = ROLES.indexOf(r);
  return (
    <>
      <p className={g.p}>{tx(r.ds)}</p>
      <DList
        rows={[
          [t('sc_d'), tx(SCOPES[r.sc])],
          [t('sc_p'), <LevelChip key="p" l="n" />],
        ]}
      />
      <p className={`${g.p} ${g.mut}`}>{t('rl_n')}</p>
      {restricted ? (
        <p className={g.p}>
          <RestrictedChip />
        </p>
      ) : (
        <ul className={g.ul}>
          {PERM.map((p) => (
            <li key={p.id}>
              <div>{tx(p.nm)}</div>
              <LevelChip l={levelOf(p, i)} />
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

function PermBody({ id }: { id: string }) {
  const { t, tx, restricted } = useGov();
  const [pid, rid] = id.split('.');
  const p = PERM_INDEX.map.get(pid ?? '');
  const r = ROLE_INDEX.map.get(rid ?? '');
  if (!p || !r) return null;
  const l = levelOf(p, ROLES.indexOf(r));
  return (
    <>
      <DList
        rows={[
          [t('mx_p'), tx(p.nm)],
          [t('px_gr'), tx(PGRP[p.g])],
          [t('mx_r'), tx(r.nm)],
          [t('px_lv'), restricted ? <RestrictedChip key="l" /> : <LevelChip key="l" l={l} />],
        ]}
      />
      {restricted ? null : (
        <>
          <p className={g.p}>{tx(LEVEL_DESC[l])}</p>
          <h3 className={g.h4}>{t('px_why')}</h3>
          <p className={g.p}>{t('px_why_b')}</p>
        </>
      )}
      <p className={`${g.p} ${g.mut}`}>{t('px_n')}</p>
    </>
  );
}

function PolicyBody({ id }: { id: string }) {
  const { t, tx, setAsk } = useGov();
  const p = POL_INDEX.map.get(id);
  if (!p) return null;
  const rv = RVQ.filter((r) => r.ref === p.id);
  return (
    <>
      <p className={g.p}>{tx(p.ds)}</p>
      <DList
        rows={[
          [t('c_ver'), <span key="v">{t('c_dr')}</span>],
          [
            t('c_ow'),
            <span key="o" className={g.mut}>
              {t('c_tba')}
            </span>,
          ],
          [t('c_st'), <StatusChip key="s" k={p.st} />],
        ]}
      />
      <h3 className={g.h4}>{t('pd_ev')}</h3>
      <p className={g.p}>
        {p.ev.map((x, i) => (
          <span key={x}>
            {i ? ', ' : ''}
            <Bd>{x}</Bd>
          </span>
        ))}
      </p>
      <h3 className={g.h4}>{t('pd_dp')}</h3>
      <p className={g.p}>
        {p.dep.map((x, i) => (
          <span key={x}>
            {i ? ', ' : ''}
            <Bd>{x}</Bd>
          </span>
        ))}
      </p>
      {rv.length ? (
        <>
          <h3 className={g.h4}>{t('pd_act')}</h3>
          {rv.map((r) => (
            <div key={r.id} className={g.rvi}>
              <div>
                <Bd>{r.id}</Bd> {tx(r.ti)}
              </div>
              <ReviewButtons id={r.id} title={tx(r.ti)} onAsk={(kind, rid) => setAsk({ kind, id: rid })} />
            </div>
          ))}
        </>
      ) : null}
      <p className={`${g.p} ${g.mut}`}>{t('pd_n')}</p>
    </>
  );
}

function ReviewBody({ id }: { id: string }) {
  const { t, tx, setAsk } = useGov();
  const r = RV_INDEX.map.get(id);
  if (!r) return null;
  return (
    <>
      <DList
        rows={[
          [t('rv_ref'), <Bd key="r">{r.ref}</Bd>],
          [t('rv_src'), r.kd],
          [t('rv_st'), <StatusChip key="s" k={r.st} />],
        ]}
      />
      <p className={g.p}>{t('rv_why')}</p>
      <ReviewButtons id={r.id} title={tx(r.ti)} onAsk={(kind, rid) => setAsk({ kind, id: rid })} />
      <p className={`${g.p} ${g.mut}`}>{t('rv_sim')}</p>
    </>
  );
}

function ModelBody({ id }: { id: string }) {
  const { t, lang } = useGov();
  const m = MDL_INDEX.map.get(id);
  if (!m) return null;
  return (
    <>
      <p className={g.p}>{t('md_dn')}</p>
      <ul className={g.ul}>
        {MFLD.map((f) => (
          <li key={f[0]}>
            <div>
              {lang === 'ar' ? f[2] : f[1]}
              <small>
                <span aria-hidden="true">—</span> {t('ph_dash')}
              </small>
            </div>
            <StatusChip k={cellStatus(m.id, f[0], f[3])} />
          </li>
        ))}
      </ul>
    </>
  );
}
