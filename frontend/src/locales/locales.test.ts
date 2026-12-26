import ar from './ar.json';
import en from './en.json';

const PLURAL = /_(zero|one|two|few|many|other)$/;
/** Replacement characters, C1 controls, UTF-8 read as a legacy code page, or runs of lost characters. */
const CORRUPT = /[\uFFFD\u0080-\u009F]|[ØÙÃÂ]|\?{2,}/;

function flatten(node: unknown, path = ''): [string, string][] {
  if (node === null || typeof node !== 'object') return [[path, String(node)]];
  return Object.entries(node).flatMap(([key, value]) => flatten(value, path ? `${path}.${key}` : key));
}

const locales = { ar: new Map(flatten(ar)), en: new Map(flatten(en)) };
const bases = (entries: Map<string, string>) =>
  new Set([...entries.keys()].map((k) => k.replace(PLURAL, '')));
const placeholders = (text: string) => [...new Set(text.match(/\{\{[^}]+\}\}/g) ?? [])].sort().join();

describe.each(Object.entries(locales))('%s locale', (_name, entries) => {
  it('has no corrupted or empty text', () => {
    const bad = [...entries].filter(([, text]) => CORRUPT.test(text) || text.trim() === '');
    expect(bad).toEqual([]);
  });
});

describe('Arabic and English locale parity', () => {
  it('defines the same keys, ignoring language-specific plural forms', () => {
    const [arabic, english] = [bases(locales.ar), bases(locales.en)];
    expect([...english].filter((k) => !arabic.has(k))).toEqual([]);
    expect([...arabic].filter((k) => !english.has(k))).toEqual([]);
  });

  it('gives every counted English message all six Arabic plural forms', () => {
    const counted = [...locales.en]
      .filter(([k]) => k.endsWith('_other') && locales.en.has(k.replace(PLURAL, '_one')))
      .map(([k]) => k.replace(PLURAL, ''))
      .filter((k) => k !== 'assessments.np'); // selected by hand in assessments/ui.tsx, not by i18next
    const missing = counted.flatMap((base) =>
      ['zero', 'one', 'two', 'few', 'many', 'other']
        .map((form) => `${base}_${form}`)
        .filter((k) => !locales.ar.has(k)),
    );
    expect(counted.length).toBeGreaterThan(0);
    expect(missing).toEqual([]);
  });

  it('uses the same placeholders in both languages', () => {
    const differing = [...locales.en]
      // Singular, dual and zero forms may spell the number out.
      .filter(([k]) => !/_(zero|one|two)$/.test(k) && locales.ar.has(k))
      .filter(([k, text]) => placeholders(text) !== placeholders(locales.ar.get(k)!));
    expect(differing).toEqual([]);
  });
});

it('uses the singular Arabic noun after round hundreds', () => {
  expect(ar.analytics.k_prog_other).toBe('{{count}} برنامج'); // 100, 200, …
});
