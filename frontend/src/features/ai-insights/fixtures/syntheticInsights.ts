import type { CohortKey } from '../../assessments/types';
import type { FeedbackExample, Insight, ThemeKey } from '../types';

/**
 * DEVELOPMENT-ONLY illustrative fixtures for AI Insights. Everything here is invented to show a layout. None of it
 * is, or stands in for, a model output, a real participant text, a prediction or a validated figure. It is imported
 * only by the development preview, so it is excluded from production builds.
 */

/** Illustrative minimum number of texts before a cohort's themes are counted (a design value, not a business rule). */
export const MIN_TEXTS = 3;

export const THEME_KEYS: readonly ThemeKey[] = [
  'pace',
  'examples',
  'materials',
  'facilitator',
  'logistics',
  'assessment',
];

export const COHORT_ORDER: readonly CohortKey[] = ['A', 'B', 'C', 'D', 'E', 'F', 'G'];

export const FEEDBACK: readonly FeedbackExample[] = [
  {
    id: 'FB-0141',
    c: 'E',
    th: 'pace',
    lg: 'ar',
    tx: 'وتيرة الوحدات كانت سريعة قليلًا، وأحتاج وقتًا أطول للتمارين.',
  },
  {
    id: 'FB-0142',
    c: 'E',
    th: 'examples',
    lg: 'en',
    tx: 'The practical examples helped, but I would like more of them in the second half.',
  },
  {
    id: 'FB-0143',
    c: 'E',
    th: 'pace',
    lg: 'en',
    tx: 'Some sessions ran long and the break schedule was unclear.',
  },
  {
    id: 'FB-0151',
    c: 'A',
    th: 'materials',
    lg: 'ar',
    tx: 'المواد التدريبية واضحة لكن بعض الشرائح مزدحمة بالنص.',
  },
  {
    id: 'FB-0152',
    c: 'A',
    th: 'facilitator',
    lg: 'en',
    tx: 'The facilitator encouraged questions and gave useful follow-up.',
  },
  { id: 'FB-0153', c: 'A', th: 'examples', lg: 'ar', tx: 'أمثلة عملية أكثر من بيئة العمل ستكون مفيدة.' },
  {
    id: 'FB-0161',
    c: 'C',
    th: 'assessment',
    lg: 'en',
    tx: 'It was not clear how the final assessment relates to the sessions.',
  },
  {
    id: 'FB-0162',
    c: 'C',
    th: 'logistics',
    lg: 'ar',
    tx: 'موعد الجلسات تغيّر أكثر من مرة وكان الإشعار متأخرًا.',
  },
  { id: 'FB-0163', c: 'C', th: 'pace', lg: 'ar', tx: 'الوتيرة مناسبة في البداية وأسرع في الأسابيع الأخيرة.' },
  {
    id: 'FB-0171',
    c: 'B',
    th: 'examples',
    lg: 'en',
    tx: 'More worked examples would make the exercises easier to follow.',
  },
  { id: 'FB-0172', c: 'B', th: 'facilitator', lg: 'ar', tx: 'المدرّب متعاون لكن وقت الأسئلة قصير.' },
  {
    id: 'FB-0181',
    c: 'D',
    th: 'materials',
    lg: 'en',
    tx: 'The handouts were helpful, though some figures were small.',
  },
  { id: 'FB-0191', c: 'F', th: 'assessment', lg: 'ar', tx: 'لم تكن تعليمات التقييم البعدي واضحة بما يكفي.' },
  {
    id: 'FB-0192',
    c: 'F',
    th: 'materials',
    lg: 'en',
    tx: 'Materials were clear, but I would like a summary page.',
  },
];

/**
 * Number of invented feedback texts per cohort, derived from FEEDBACK so a count can never disagree with its texts
 * (G has none: "no text"). Never more than the cohort's enrolments (asserted by a test).
 */
export const TEXT_COUNTS: Record<CohortKey, number> = { A: 0, B: 0, C: 0, D: 0, E: 0, F: 0, G: 0 };
FEEDBACK.forEach((f) => {
  TEXT_COUNTS[f.c] += 1;
});

/** Synthetic theme mentions per cohort (ordered A..G), also derived from FEEDBACK: one illustrative theme tag per text. */
export const THEME_MENTIONS = Object.fromEntries(
  THEME_KEYS.map((k) => [k, COHORT_ORDER.map((c) => FEEDBACK.filter((f) => f.th === k && f.c === c).length)]),
) as unknown as Record<ThemeKey, readonly number[]>;

/** Illustrative contributing factors: direction only. Bars are all the same length, so no importance is implied. */
export const FACTORS: readonly { key: 'fa1' | 'fa2' | 'fa3' | 'fa4'; dir: 1 | -1 }[] = [
  { key: 'fa1', dir: 1 },
  { key: 'fa2', dir: -1 },
  { key: 'fa3', dir: 1 },
  { key: 'fa4', dir: -1 },
];

export const INSIGHTS: readonly Insight[] = [
  { id: 'P-A', ty: 'pred', c: 'A', rs: 'needs' },
  { id: 'P-B', ty: 'pred', c: 'B', rs: 'needs' },
  { id: 'P-C', ty: 'pred', c: 'C', rs: 'needs' },
  { id: 'P-D', ty: 'pred', c: 'D', rs: 'needs' },
  { id: 'P-E', ty: 'pred', c: 'E', rs: 'needs' },
  { id: 'P-F', ty: 'pred', c: 'F', rs: 'needs' },
  { id: 'P-G', ty: 'pred', c: 'G', rs: 'needs' },
  { id: 'N-01', ty: 'nlp', c: 'E', th: 'pace', rs: 'needs' },
  { id: 'N-02', ty: 'nlp', c: 'A', th: 'examples', rs: 'reviewed' },
  { id: 'R-01', ty: 'rec', c: 'C', k: 'skill', rs: 'needs' },
  { id: 'R-02', ty: 'rec', c: 'A', k: 'await', rs: 'needs' },
  { id: 'R-03', ty: 'rec', c: 'E', k: 'theme', rs: 'needs' },
  { id: 'R-04', ty: 'rec', c: 'G', k: 'none', rs: 'needs' },
  { id: 'R-05', ty: 'rec', c: 'E', k: 'skill', rs: 'deferred' },
];

/**
 * Invented bar heights for the "illustrative probability distribution". A smooth made-up shape per cohort so the
 * layout can be seen. These are not probabilities, not predictions and not derived from any data.
 */
export function illustrativeShape(c: CohortKey): number[] {
  const k = COHORT_ORDER.indexOf(c);
  const raw: number[] = [];
  let sum = 0;
  for (let i = 0; i < 10; i++) {
    const v =
      1 + 6 * Math.exp(-Math.pow(i - (2.5 + k * 0.9), 2) / (3 + (k % 3))) + (i % 3 === k % 3 ? 0.6 : 0);
    raw.push(v);
    sum += v;
  }
  return raw.map((v) => Math.round((v / sum) * 100));
}
