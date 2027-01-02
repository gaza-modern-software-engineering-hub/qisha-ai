import type {
  ActivityEvent,
  CohortId,
  Enrollment,
  ParticipantFilters,
  Program,
  ProgramStats,
  SkillId,
  SkillScore,
  StatusFilter,
  TrainingDataset,
} from './types';

export const PAGE_SIZE = 8;

/** Rounded mean of the non-missing values; null when there is nothing to average (missing is never 0). */
export function avg(values: readonly (number | null | undefined)[]): number | null {
  const v = values.filter((x): x is number => x !== null && x !== undefined);
  return v.length ? Math.round(v.reduce((s, x) => s + x, 0) / v.length) : null;
}

export const getProgram = (d: TrainingDataset, id: string | undefined): Program | undefined =>
  d.programs.find((p) => p.id === id);
export const enrollmentsOf = (d: TrainingDataset, prog: string): Enrollment[] =>
  d.enrollments.filter((e) => e.prog === prog);
export const enrollmentsFor = (d: TrainingDataset, pid: string): Enrollment[] =>
  d.enrollments.filter((e) => e.pid === pid);

/** Unique participant references, sorted. */
export const participantIds = (d: TrainingDataset): string[] =>
  [...new Set(d.enrollments.map((e) => e.pid))].sort();

export function programStats(d: TrainingDataset, id: string): ProgramStats {
  const es = enrollmentsOf(d, id);
  const co = [...new Set(es.map((e) => e.coh))].sort() as CohortId[];
  return {
    es,
    n: es.length,
    co,
    prog: es.length ? (avg(es.map((e) => e.progress)) ?? 0) : 0,
    pre: avg(es.map((e) => e.pre)),
    post: avg(es.map((e) => e.post)),
    withPre: es.filter((e) => e.pre !== null).length,
    withPost: es.filter((e) => e.post !== null).length,
  };
}

/** Pre/post records, newest first (ties by participant number). */
export function activityEvents(d: TrainingDataset, filter?: (e: Enrollment) => boolean): ActivityEvent[] {
  const out: ActivityEvent[] = [];
  for (const e of d.enrollments) {
    if (filter && !filter(e)) continue;
    if (e.preD) out.push({ d: e.preD, t: 'pre', e });
    if (e.postD) out.push({ d: e.postD, t: 'post', e });
  }
  return out.sort((a, b) => (a.d < b.d ? 1 : a.d > b.d ? -1 : a.e.num - b.e.num));
}

export function filterPrograms(d: TrainingDataset, query: string, status: StatusFilter): Program[] {
  const q = query.trim().toLowerCase();
  return d.programs.filter(
    (p) =>
      (status === 'all' || p.st === status) && (!q || `${p.en} ${p.ar} ${p.id}`.toLowerCase().includes(q)),
  );
}

export function filterParticipants(d: TrainingDataset, f: ParticipantFilters): string[] {
  const q = f.q.trim().toLowerCase();
  return participantIds(d).filter((id) => {
    const es = enrollmentsFor(d, id);
    return (
      (!q || id.toLowerCase().includes(q)) &&
      (f.prog === 'all' || es.some((e) => e.prog === f.prog)) &&
      (f.coh === 'all' || es.some((e) => e.coh === f.coh))
    );
  });
}

/** Cohorts offered by the cohort filter: all, or only those belonging to the chosen program. */
export const cohortOptions = (d: TrainingDataset, prog: string): CohortId[] =>
  (Object.keys(d.cohorts) as CohortId[]).filter((c) => prog === 'all' || d.cohortToProgram[c] === prog);

export function paginate<T>(rows: readonly T[], page: number, size = PAGE_SIZE) {
  const pages = Math.max(1, Math.ceil(rows.length / size));
  const current = Math.min(Math.max(1, page), pages);
  const from = (current - 1) * size;
  const to = Math.min(rows.length, from + size);
  return { page: current, pages, from, to, slice: rows.slice(from, to), total: rows.length };
}

export function skillsFor(es: readonly Enrollment[], keys: readonly SkillId[]): SkillScore[] {
  return keys.map((k) => {
    const pre: (number | null)[] = [];
    const post: (number | null)[] = [];
    for (const e of es)
      for (const s of e.sk)
        if (s.k === k) {
          pre.push(s.pre);
          post.push(s.post);
        }
    return { k, pre: avg(pre), post: avg(post) };
  });
}

export const lastActivity = (es: readonly Enrollment[]): string =>
  es.reduce((m, e) => {
    const x = [e.preD, e.postD]
      .filter((v): v is string => Boolean(v))
      .sort()
      .pop();
    return x && x > m ? x : m;
  }, '');

export function assessmentsRecorded(d: TrainingDataset): number {
  return (
    d.enrollments.filter((e) => e.pre !== null).length + d.enrollments.filter((e) => e.post !== null).length
  );
}

export interface CohortGroup {
  c: CohortId;
  n: number;
  progress: number | null;
  pre: number | null;
  post: number | null;
}
export function cohortGroups(s: ProgramStats): CohortGroup[] {
  return s.co.map((c) => {
    const es = s.es.filter((e) => e.coh === c);
    return {
      c,
      n: es.length,
      progress: avg(es.map((e) => e.progress)),
      pre: avg(es.map((e) => e.pre)),
      post: avg(es.map((e) => e.post)),
    };
  });
}

/** Progress bands: finished (100), under way (1–99), not started (0). */
export function progressBands(es: readonly Enrollment[]) {
  return {
    fin: es.filter((e) => e.progress === 100).length,
    run: es.filter((e) => e.progress > 0 && e.progress < 100).length,
    no: es.filter((e) => e.progress === 0).length,
  };
}
