import { describe, expect, it } from 'vitest';
import { syntheticAdapter } from '../assessments/adapter';
import {
  BDEP,
  DSET,
  ECAT,
  EVENTS,
  FIND,
  MRDY,
  IMPS,
  ODEC,
  PCAT,
  PERM,
  POLS,
  PSTEPS,
  RETD,
  RETN,
  ROLES,
  RVQ,
} from './fixtures/data';
import { STATUS_LABEL } from './fixtures/vocab';
import {
  buildIndex,
  checkIntegrity,
  completeness,
  datasetCounts,
  filterDatasets,
  filterEvents,
  filterPermissions,
  grantsAnything,
  levelCounts,
  levelOf,
  matches,
  openReviewItems,
  paginate,
  parseDrawer,
  pct0,
  pct1,
  referenceStats,
  reportTypeAccess,
  sanitizeFilters,
  sortRows,
} from './model';
import type { Decisions } from './model';

const data = syntheticAdapter.getDataset();
const params = (o: Record<string, string>) => (k: string) => o[k] ?? null;

describe('reference values come from the dataset, not from literals', () => {
  const r = referenceStats(data);
  it('matches the approved reference numbers', () => {
    expect(r).toMatchObject({
      programs: 6,
      cohorts: 7,
      participants: 24,
      enrolments: 28,
      records: 53,
      completedRecords: 39,
      preCompleted: 25,
      postCompleted: 14,
      pairs: 14,
      awaitingPost: 11,
      withoutPre: 3,
      slots: 80,
      slotsScored: 71,
    });
  });
  it('keeps participants and enrolments as different counts', () => {
    expect(r.participants).not.toBe(r.enrolments);
    expect(r.multiEnrolled).toBe(4);
    expect(pct0(r.pairs, r.enrolments)).toBe('50%');
    expect(pct1(r.pairs, r.enrolments)).toBe('50.0%');
  });
  it('never turns an empty denominator into 0%', () => {
    expect(pct0(0, 0)).toBeNull();
    expect(pct1(3, 0)).toBeNull();
  });
});

describe('fixture counts reconcile with the dataset', () => {
  const counts = datasetCounts(data);
  it('each dataset record count equals the computed count', () => {
    for (const d of DSET) expect(counts[d.id], d.id).toBe(d.n);
  });
  it('completeness fractions are recorded/tracked from the data and never exceed 100%', () => {
    const c = completeness(data);
    expect(c['DS-01']).toEqual([22, 24]);
    expect(c['DS-04']).toEqual([67, 84]);
    expect(c['DS-05']).toEqual([39, 53]);
    expect(c['DS-06']).toEqual([71, 80]);
    for (const [a, b] of Object.values(c)) expect(a).toBeLessThanOrEqual(b);
    expect(c['DS-07']).toBeUndefined();
  });
  it('findings quote the same numbers the data produces', () => {
    const r = referenceStats(data);
    const t = (id: string) => FIND.find((f) => f.id === id)?.ti[0] ?? '';
    expect(t('DQ-01')).toContain(String(r.awaitingPost));
    expect(t('DQ-02')).toContain(String(r.withoutPre));
    expect(t('DQ-04')).toContain(String(r.slots - r.slotsScored));
    expect(t('DQ-04')).toContain(String(r.slots));
    expect(t('DQ-03')).toContain(`${Math.round((r.pairs / r.enrolments) * 100)}%`);
  });
  it('import batches: accepted + flagged never exceeds rows', () => {
    for (const m of IMPS) expect(m.ok + m.flag).toBeLessThanOrEqual(m.rows);
    expect(IMPS.find((m) => m.id === 'IMP-04')).toMatchObject({ ok: 0, flag: 2 });
  });
});

describe('fixture integrity', () => {
  it('has no duplicate ids and no dangling references', () => {
    expect(checkIntegrity()).toEqual([]);
  });
  it('has the approved fixture sizes', () => {
    expect([DSET.length, PCAT.length, ROLES.length, PERM.length, EVENTS.length, POLS.length]).toEqual([
      7, 7, 5, 21, 40, 7,
    ]);
    expect([RVQ.length, ODEC.length, BDEP.length, ECAT.length]).toEqual([9, 8, 8, 7]);
    expect(PERM.every((p) => p.lv.length === ROLES.length)).toBe(true);
  });
  it('every audit record is an event with a known status word', () => {
    for (const e of EVENTS) expect(STATUS_LABEL[e.st]).toBeDefined();
    expect(new Set(EVENTS.map((e) => e.id)).size).toBe(EVENTS.length);
  });
  it('duplicate identifiers are reported and the first record wins', () => {
    const ix = buildIndex([
      { id: 'A', v: 1 },
      { id: 'B', v: 2 },
      { id: 'A', v: 3 },
    ]);
    expect(ix.duplicates).toEqual(['A']);
    expect(ix.map.get('A')?.v).toBe(1);
  });
  it('retention proposals are all options of the proposal list and none is approved', () => {
    for (const r of RETN) expect(r.opt).toContain(RETD[r.id]);
    expect(POLS.every((p) => p.st !== 'reviewed')).toBe(true);
  });
  it('every backend step that touches stored data is unavailable, never simulated', () => {
    const exec = PSTEPS.find((s) => s[0] === 'Execution on stored data');
    expect(exec?.[2]).toBe('unavailable');
  });
});

describe('permissions are proposals that default to no access', () => {
  it('21 permissions x 5 roles, every letter is a defined level', () => {
    for (const p of PERM)
      for (let i = 0; i < ROLES.length; i += 1)
        expect(['x', 'a', 'v', 'e', 'r', 'n']).toContain(levelOf(p, i));
  });
  it('participant-level rows and the identity mapping are Not configured for every role', () => {
    const par = PERM.filter((p) => p.g === 'par');
    expect(par).toHaveLength(3);
    for (const p of par) expect(p.lv).toBe('nnnnn');
  });
  it('an unknown level letter is treated as Not configured and grants nothing', () => {
    expect(levelOf({ ...PERM[0]!, lv: '?????' }, 0)).toBe('n');
    expect(grantsAnything('n')).toBe(false);
    expect(grantsAnything('x')).toBe(false);
    expect(grantsAnything('a')).toBe(true);
  });
  it('level counts per role add up to all permissions', () => {
    for (let i = 0; i < ROLES.length; i += 1) {
      const c = levelCounts(i);
      expect(Object.values(c).reduce((a, b) => a + b, 0)).toBe(PERM.length);
      expect(c.n).toBe(3);
    }
  });
  it('only the Institutional Administrator holds Review on every governance area', () => {
    const gov = PERM.filter((p) => p.g === 'gov');
    const i = ROLES.findIndex((r) => r.id === 'adm');
    expect(gov.filter((p) => levelOf(p, i) === 'r').length).toBeGreaterThanOrEqual(5);
    const viewer = ROLES.findIndex((r) => r.id === 'vwr');
    expect(gov.some((p) => levelOf(p, viewer) === 'r')).toBe(false);
  });
  it('report-type access counts exclude No access', () => {
    for (const r of ROLES) expect(reportTypeAccess(r)).toBeLessThanOrEqual(3);
  });
  it('filters never merge groups', () => {
    const names = (p: (typeof PERM)[number]) => p.nm[0];
    const mod = filterPermissions({ g: 'mod' }, names, () => 'Modules');
    expect(mod.every((p) => p.g === 'mod')).toBe(true);
    expect(filterPermissions({ g: 'par' }, names, () => '').length).toBe(3);
  });
});

describe('filters, search, sort and pagination', () => {
  const name = (d: (typeof DSET)[number]) => d.nm[0];
  const cat = (d: (typeof DSET)[number]) => d.cat;
  it('combines category and status without leaking other rows', () => {
    const rows = filterDatasets({ c: 'program', s: 'reviewed' }, name, cat);
    expect(rows.map((d) => d.id)).toEqual(['DS-01', 'DS-02']);
    expect(filterDatasets({ c: 'program', s: 'attention' }, name, cat)).toEqual([]);
  });
  it('search matches id, name and batch and is case-insensitive', () => {
    expect(filterDatasets({ q: 'imp-03' }, name, cat).map((d) => d.id)).toEqual(['DS-05', 'DS-06', 'DS-07']);
    expect(matches('  ', ['x'])).toBe(true);
    expect(matches('zzz', ['abc'])).toBe(false);
  });
  it('audit filters combine category, module, status and month', () => {
    const names = {
      title: (e: (typeof EVENTS)[number]) => e.ti[0],
      cat: (e: (typeof EVENTS)[number]) => e.cat,
      role: (e: (typeof EVENTS)[number]) => e.ar,
    };
    const attention = filterEvents({ s: 'attention' }, names);
    expect(attention).toHaveLength(6);
    expect(attention.every((e) => e.st === 'attention')).toBe(true);
    const month = filterEvents({ p: EVENTS[0]!.ts.slice(0, 7) }, names);
    expect(month.every((e) => e.ts.startsWith(EVENTS[0]!.ts.slice(0, 7)))).toBe(true);
    expect(filterEvents({ q: 'no-such-thing' }, names)).toEqual([]);
  });
  it('paginate clamps a stale page after filtering and never returns an empty slice', () => {
    const rows = Array.from({ length: 12 }, (_, i) => i);
    expect(paginate(rows, 99, 5)).toMatchObject({ page: 3, pages: 3, from: 11, to: 12 });
    expect(paginate(rows, -4, 5).page).toBe(1);
    expect(paginate(rows, Number.NaN, 5).page).toBe(1);
    expect(paginate([], 3, 5)).toMatchObject({ page: 1, pages: 1, from: 0, to: 0, rows: [] });
  });
  it('sorts text with the language collator and numbers numerically', () => {
    expect(sortRows(['b', 'a', 'c'], (x) => x, 1, 'en')).toEqual(['a', 'b', 'c']);
    expect(sortRows([10, 2, 33], (x) => x, -1, 'en')).toEqual([33, 10, 2]);
  });
});

describe('URL filters and detail references are validated', () => {
  it('keeps known values and drops unknown ones with a report', () => {
    const r = sanitizeFilters('data', params({ c: 'program', s: 'bogus', q: 'x'.repeat(200) }));
    expect(r.filters.c).toBe('program');
    expect(r.filters.s).toBeUndefined();
    expect(r.invalid).toEqual(['s']);
    expect(r.filters.q).toHaveLength(80);
  });
  it('ignores filter keys that do not belong to the view', () => {
    const r = sanitizeFilters('overview', params({ c: 'program', q: 'x' }));
    expect(r.filters).toEqual({});
    expect(r.invalid).toEqual([]);
  });
  it('"all" and empty values are not filters', () => {
    expect(sanitizeFilters('audit', params({ c: 'all', m: '', q: '   ' })).filters).toEqual({});
  });
  it('validates every audit filter value against the fixtures', () => {
    const r = sanitizeFilters(
      'audit',
      params({ c: ECAT[0]![0], m: 'assessments', s: 'pending', p: 'not-a-month' }),
    );
    expect(r.filters).toMatchObject({ c: ECAT[0]![0], m: 'assessments', s: 'pending' });
    expect(r.invalid).toEqual(['p']);
  });
  it('parses detail references and rejects unknown ones instead of guessing', () => {
    expect(parseDrawer(null)).toBeNull();
    expect(parseDrawer('ds:DS-04')).toEqual({ type: 'ds', id: 'DS-04' });
    expect(parseDrawer('perm:m-dash.adm')).toEqual({ type: 'perm', id: 'm-dash.adm' });
    expect(parseDrawer('ds:DS-99')).toBe('invalid');
    expect(parseDrawer('perm:nope.adm')).toBe('invalid');
    expect(parseDrawer('zz:1')).toBe('invalid');
    expect(parseDrawer('garbage')).toBe('invalid');
  });
});

describe('simulated decisions are local and change nothing real', () => {
  it('open items shrink by the simulated ones and the fixtures stay untouched', () => {
    const before = JSON.stringify(RVQ);
    const dec: Decisions = { 'RV-01': { d: 'approve', note: 'x' }, 'RV-02': { d: 'reject', note: '' } };
    expect(openReviewItems({})).toHaveLength(9);
    expect(openReviewItems(dec)).toHaveLength(7);
    expect(JSON.stringify(RVQ)).toBe(before);
    expect(RVQ.find((r) => r.id === 'RV-01')?.st).toBe('review');
  });
  it('no policy is approved or reviewed by default', () => {
    for (const p of POLS) expect(['approved', 'reviewed']).not.toContain(p.st);
    expect(POLS.every((p) => p.ev.length > 0)).toBe(true);
  });
});

describe('review regressions (model)', () => {
  const names = { title: () => '', cat: () => '', role: () => 'Analyst' };
  it('restricted audit search cannot recover the hidden actor', () => {
    const all = filterEvents({}, names, true).length;
    expect(filterEvents({ q: 'ACT-04' }, names, true).length).toBe(0);
    expect(filterEvents({ q: 'Analyst' }, names, true).length).toBe(0);
    expect(filterEvents({}, names, true).length).toBe(all);
    expect(filterEvents({ q: 'ACT-04' }, names, false).length).toBeGreaterThan(0);
  });
  it('report-type access never counts a Not configured level as access', () => {
    for (const r of ROLES) {
      const i = ROLES.indexOf(r);
      const granted = PERM.filter((p) => p.g === 'rep').filter((p) => grantsAnything(levelOf(p, i))).length;
      expect(reportTypeAccess(r)).toBe(granted);
    }
  });
});

describe('fixture prose quotes the dataset-derived numbers (both languages)', () => {
  const r = referenceStats(syntheticAdapter.getDataset());
  const nums = (t: readonly [string, string]) => t.map((x) => (x.match(/\d+/g) ?? []).map(Number));
  const has = (t: readonly [string, string], n: number) => nums(t).every((a) => a.includes(n));
  it('DQ-03 and the descriptive-readiness line quote pairs and enrolments', () => {
    const dq3 = FIND.find((f) => f.id === 'DQ-03')!;
    expect(has(dq3.de, r.pairs)).toBe(true);
    expect(has(dq3.de, r.enrolments)).toBe(true);
    const rd = MRDY.find((m) => m.id === 'rd-1')!;
    expect(has(rd.de, r.pairs)).toBe(true);
    expect(has(rd.de, r.enrolments)).toBe(true);
  });
  it('DQ-06 quotes participants, enrolments and the multi-enrolled count', () => {
    const dq6 = FIND.find((f) => f.id === 'DQ-06')!;
    expect(has(dq6.de, r.participants)).toBe(true);
    expect(has(dq6.de, r.enrolments)).toBe(true);
    expect(has(dq6.ti, r.multiEnrolled)).toBe(true);
  });
  it('RV-03 quotes the number of enrolments without a pre-assessment', () => {
    expect(has(RVQ.find((q) => q.id === 'RV-03')!.ti, r.withoutPre)).toBe(true);
  });
});
