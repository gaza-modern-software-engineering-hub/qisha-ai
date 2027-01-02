import { useRef, useState, type KeyboardEvent } from 'react';
import { useGov } from '../context';
import { AREV, PERM, PGRP, ROLES, SCOPES } from '../fixtures/data';
import { LEVEL_DESC, LEVEL_KEYS, LEVEL_LABEL } from '../fixtures/vocab';
import { filterPermissions, grantsAnything, levelOf, reportTypeAccess, reportTypeTotal } from '../model';
import { StateBox } from '../shared';
import {
  Banner,
  Bd,
  FilterBar,
  GIcon,
  LevelChip,
  Open,
  RestrictedChip,
  SearchField,
  Sel,
  Section,
  Steps,
  g,
  tstyles,
} from '../ui';
import type { LevelKey, PermGroup, PermRec } from '../types';
import { LEVEL_ICON } from '../fixtures/vocab';

const GROUPS: PermGroup[] = ['mod', 'gov', 'par', 'rep'];

export function AccessView() {
  const { t, tx, lang, filters, setFilter, resetFilters, sim, restricted, state, dispatch, openDrawer, say } =
    useGov();
  const rtl = lang === 'ar';
  const role = ROLES.find((r) => r.id === state.role) ?? ROLES[0]!;
  const roleIdx = ROLES.indexOf(role);
  const asRole = ROLES.find((r) => r.id === state.asRole) ?? ROLES[0]!;
  const asIdx = ROLES.indexOf(asRole);
  const perms =
    sim === 'noresults'
      ? []
      : filterPermissions(
          filters,
          (p) => tx(p.nm),
          (p) => tx(PGRP[p.g]),
        );
  const hidden = PERM.filter((p) => !grantsAnything(levelOf(p, asIdx)));

  /* Roving focus inside the matrix: one tab stop, arrows follow the reading direction. */
  const grid = useRef<HTMLTableElement>(null);
  const [active, setActive] = useState<[number, number]>([0, 0]);
  const groupsShown = GROUPS.filter((gr) => perms.some((p) => p.g === gr));
  const ordered = groupsShown.flatMap((gr) => perms.filter((p) => p.g === gr));
  const rowOf = new Map(ordered.map((p, i) => [p.id, i]));
  const rowsN = ordered.length;
  const [stopR, stopC] = active[0] < rowsN ? active : [0, 0];
  const move = (r: number, c: number) => {
    const rr = Math.max(0, Math.min(rowsN - 1, r));
    const cc = Math.max(0, Math.min(ROLES.length - 1, c));
    setActive([rr, cc]);
    grid.current?.querySelector<HTMLButtonElement>(`button[data-r="${rr}"][data-c="${cc}"]`)?.focus();
  };
  const onGridKey = (e: KeyboardEvent<HTMLTableElement>) => {
    const b = (e.target as HTMLElement).closest<HTMLButtonElement>('button[data-r]');
    if (!b) return;
    const r = Number(b.dataset.r);
    const c = Number(b.dataset.c);
    const fwd = rtl ? -1 : 1;
    let next: [number, number] | null = null;
    if (e.key === 'ArrowRight') next = [r, c + fwd];
    else if (e.key === 'ArrowLeft') next = [r, c - fwd];
    else if (e.key === 'ArrowDown') next = [r + 1, c];
    else if (e.key === 'ArrowUp') next = [r - 1, c];
    else if (e.key === 'Home') next = e.ctrlKey ? [0, 0] : [r, 0];
    else if (e.key === 'End') next = e.ctrlKey ? [rowsN - 1, ROLES.length - 1] : [r, ROLES.length - 1];
    if (!next) return;
    e.preventDefault();
    move(next[0], next[1]);
  };

  const onRoleKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement).getAttribute('role') !== 'radio') return;
    const i = ROLES.findIndex((r) => r.id === state.role);
    const fwd = rtl ? -1 : 1;
    let n = -1;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') n = i + (e.key === 'ArrowRight' ? fwd : 1);
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') n = i - (e.key === 'ArrowLeft' ? fwd : 1);
    else if (e.key === 'Home') n = 0;
    else if (e.key === 'End') n = ROLES.length - 1;
    if (n < 0 || n >= ROLES.length) return;
    e.preventDefault();
    const group = e.currentTarget;
    dispatch({ type: 'role', id: ROLES[n]!.id });
    window.setTimeout(() => group.querySelector<HTMLElement>('[aria-checked="true"]')?.focus(), 0);
  };

  return (
    <div className={g.wrap}>
      <Banner tone="warn" icon="key" title={t('ac_nc_t')}>
        {t('ac_nc_s')}
      </Banner>

      <Section id="roles" title={t('rl_t')} sub={t('rl_s')}>
        <div className={g.roles} role="radiogroup" aria-label={t('rl_pick')} onKeyDown={onRoleKey}>
          {ROLES.map((r) => {
            const on = r.id === role.id;
            return (
              <div key={r.id} className={`${g.role} ${on ? g.on : ''}`}>
                <button
                  type="button"
                  role="radio"
                  aria-checked={on}
                  tabIndex={on ? 0 : -1}
                  className={g.rb}
                  onClick={() => dispatch({ type: 'role', id: r.id })}
                >
                  <GIcon name={on ? 'check2' : 'user'} />
                  {tx(r.nm)}
                </button>
                <p>{tx(r.ds)}</p>
                <Open type="role" id={r.id}>
                  {t('c_det')}
                  <span className={g.sr}> — {tx(r.nm)}</span>
                </Open>
              </div>
            );
          })}
        </div>
        <p className={`${g.p} ${g.mut}`}>{t('rl_n')}</p>
      </Section>

      <Section id="matrix" title={t('mx_l')} sub={t('mx_s')}>
        <ul className={g.lgh} aria-label={t('px_lv')} style={{ listStyle: 'none', padding: 0, margin: 0 }}>
          {LEVEL_KEYS.map((l) => (
            <li key={l}>
              <LevelChip l={l} />
            </li>
          ))}
        </ul>
        <ul className={g.lg}>
          {LEVEL_KEYS.map((l: LevelKey) => (
            <li key={l}>
              <span>
                <b>{tx(LEVEL_LABEL[l])}</b>: {tx(LEVEL_DESC[l])}
              </span>
            </li>
          ))}
        </ul>
        {restricted ? (
          <Banner tone="lock" icon="lock" title={t('res_t')}>
            {t('res_s')}
          </Banner>
        ) : (
          <>
            <FilterBar count={perms.length} total={PERM.length}>
              <SearchField id="gv-q-px" placeholder={t('f_px')} />
              <Sel
                id="gv-g-px"
                label={t('f_grp')}
                value={filters.g ?? 'all'}
                onChange={(v) => setFilter('g', v)}
                options={[['all', t('a_all')], ...GROUPS.map((k) => [k, tx(PGRP[k])] as [string, string])]}
              />
            </FilterBar>
            {perms.length ? (
              <div
                className={g.mxw}
                tabIndex={0}
                role="region"
                aria-label={`${t('mx_l')} · ${t('kb_scroll')}`}
              >
                <table className={g.mx} ref={grid} onKeyDown={onGridKey} aria-describedby="gv-mx-hint">
                  <caption>{t('mx_l')}</caption>
                  <thead>
                    <tr>
                      <th scope="col" className={g.c1}>
                        {t('mx_p')}
                      </th>
                      {ROLES.map((r, i) => (
                        <th
                          key={r.id}
                          scope="col"
                          className={i === roleIdx ? g.hl : undefined}
                          aria-current={i === roleIdx ? 'true' : undefined}
                        >
                          {tx(r.nm)}
                          {i === roleIdx ? <span className={g.sr}> — {t('rl_on')}</span> : null}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  {groupsShown.map((gr) => (
                    <tbody key={gr}>
                      <tr className={g.gr}>
                        <th scope="rowgroup" colSpan={ROLES.length + 1}>
                          {tx(PGRP[gr])}
                        </th>
                      </tr>
                      {perms
                        .filter((p: PermRec) => p.g === gr)
                        .map((p) => {
                          const ri = rowOf.get(p.id) ?? 0;
                          return (
                            <tr key={p.id}>
                              <th scope="row" className={g.c1}>
                                {tx(p.nm)}
                              </th>
                              {ROLES.map((r, ci) => {
                                const l = levelOf(p, ci);
                                return (
                                  <td key={r.id} className={ci === roleIdx ? g.hl : undefined}>
                                    <button
                                      type="button"
                                      className={`${g.cell} ${g[`l-${l}`]}`}
                                      data-r={ri}
                                      data-c={ci}
                                      tabIndex={ri === stopR && ci === stopC ? 0 : -1}
                                      aria-haspopup="dialog"
                                      aria-label={t('mx_cell', {
                                        p: tx(p.nm),
                                        r: tx(r.nm),
                                        l: tx(LEVEL_LABEL[l]),
                                      })}
                                      onClick={(e) => {
                                        setActive([ri, ci]);
                                        openDrawer('perm', `${p.id}.${r.id}`, e.currentTarget);
                                      }}
                                    >
                                      <GIcon name={LEVEL_ICON[l]} />
                                      <span>{tx(LEVEL_LABEL[l])}</span>
                                    </button>
                                  </td>
                                );
                              })}
                            </tr>
                          );
                        })}
                    </tbody>
                  ))}
                </table>
              </div>
            ) : (
              <StateBox
                kind="nd"
                title={t('st_nr_t')}
                body={t('st_nr_s')}
                action="reset"
                onAction={resetFilters}
              />
            )}
            <p id="gv-mx-hint" className={`${g.p} ${g.mut}`}>
              {t('mx_hint')} {t('px_n')}
            </p>
          </>
        )}
      </Section>

      <div className={g.g2}>
        <Section id="asrole" title={t('as_t')} sub={t('as_s')}>
          <Sel
            id="gv-as"
            label={t('as_r')}
            value={asRole.id}
            onChange={(v) => dispatch({ type: 'asRole', id: v })}
            options={ROLES.map((r) => [r.id, tx(r.nm)] as [string, string])}
          />
          <h3 className={g.h4}>{t('as_rs')}</h3>
          {restricted ? (
            <p className={g.p}>
              <RestrictedChip />
            </p>
          ) : hidden.length ? (
            <ul className={g.ul}>
              {hidden.map((p) => (
                <li key={p.id}>
                  <div>{tx(p.nm)}</div>
                  <LevelChip l={levelOf(p, asIdx)} />
                </li>
              ))}
            </ul>
          ) : (
            <p className={`${g.p} ${g.mut}`}>{t('as_none')}</p>
          )}
        </Section>
        <Section id="scope" title={t('sc_t')} sub={t('sc_s')}>
          <div className={g.tw} tabIndex={0} role="region" aria-label={`${t('sc_t')} · ${t('kb_scroll')}`}>
            <table className={g.tbl}>
              <caption>{t('sc_t')}</caption>
              <thead>
                <tr>
                  <th scope="col">{t('mx_r')}</th>
                  <th scope="col">{t('sc_d')}</th>
                  <th scope="col">{t('sc_p')}</th>
                  <th scope="col">{t('sc_rp')}</th>
                </tr>
              </thead>
              <tbody>
                {ROLES.map((r) => (
                  <tr key={r.id}>
                    <th scope="row">{tx(r.nm)}</th>
                    <td>{tx(SCOPES[r.sc])}</td>
                    <td>
                      <LevelChip l="n" />
                    </td>
                    <td>
                      {restricted ? (
                        <RestrictedChip />
                      ) : (
                        <>
                          <Bd>
                            {reportTypeAccess(r)}/{reportTypeTotal()}
                          </Bd>{' '}
                          <small>{t('sc_rt')}</small>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Section>
      </div>

      <Section id="areview" title={t('av_t')} sub={t('av_s')}>
        <Steps items={AREV} />
        <p className={g.p}>{t('av_sod')}</p>
        <div className={g.row}>
          <button
            type="button"
            className={`${tstyles.bt} ${tstyles.pr}`}
            aria-pressed={state.areview}
            aria-disabled={restricted || undefined}
            onClick={() => {
              if (restricted) {
                say(t('rv_res'));
                return;
              }
              dispatch({ type: 'areview' });
              say(state.areview ? t('av_off') : t('av_on'));
            }}
          >
            <GIcon name="flask" />
            {t('av_go')}
          </button>
          {state.areview ? <small>{t('av_on')}</small> : null}
        </div>
      </Section>
    </div>
  );
}
