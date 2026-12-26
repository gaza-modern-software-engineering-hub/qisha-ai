// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync } from 'node:fs';

/**
 * Contrast of the semantic tokens against the surfaces they actually sit on. Values are read from tokens.css, so a
 * palette edit that breaks a pairing fails here. Non-text graphics need 3:1 (WCAG 1.4.11), text 4.5:1.
 */
const css: string = readFileSync('src/styles/tokens.css', 'utf8');

function block(selector: string): Record<string, string> {
  const start = css.indexOf(selector);
  const open = css.indexOf('{', start);
  const close = css.indexOf('\n}', open);
  const out: Record<string, string> = {};
  for (const m of css.slice(open, close).matchAll(/--([\w-]+):\s*([^;]+);/g)) out[m[1]] = m[2].trim();
  return out;
}
const light = block(':root {');
const dark = { ...light, ...block(":root[data-theme='dark']") };

const rgb = (hex: string): number[] => {
  const h = hex.replace('#', '');
  return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
};
const lum = ([r, g, b]: number[]) => {
  const f = (c: number) => ((c /= 255) <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
};
const ratio = (a: string, b: string) => {
  const [hi, lo] = [lum(rgb(a)), lum(rgb(b))].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};
const resolve = (t: Record<string, string>, v: string): string => {
  const m = /^var\(--([\w-]+)\)$/.exec(v);
  return m ? resolve(t, t[m[1]]) : v;
};
const tok = (t: Record<string, string>, name: string) => resolve(t, t[name]);

describe('gold outline of pre-assessment marks (Light)', () => {
  it('uses the approved #946200 semantic token', () => {
    expect(light['color-pre-outline'].toLowerCase()).toBe('#946200');
  });
  it.each(['surface', 'canvas', 'pre', 'accent-tint', 'support-1'])(
    'has at least 3:1 against the real adjacent background (%s)',
    (bg) => {
      expect(ratio(tok(light, 'color-pre-outline'), tok(light, `color-${bg}`))).toBeGreaterThanOrEqual(3);
    },
  );
  it('does not recolour the brand gold or the post series', () => {
    expect(light['color-accent'].toLowerCase()).toBe('#f5c36a');
    expect(light['color-pre']).toBe('var(--color-accent)');
    expect(light['color-post']).toBe('var(--color-primary-dark)');
  });
  it('adds no outline in Dark, where the gold fill already stands out from the surface', () => {
    expect(dark['color-pre-outline']).toBe('transparent');
    expect(ratio(tok(dark, 'color-pre'), tok(dark, 'color-surface'))).toBeGreaterThanOrEqual(3);
  });
});

describe('duplicate semantic roles share one source', () => {
  it('keeps the focus colour in a single token in both themes', () => {
    expect(light['color-focus']).toBe('var(--color-focus-ring)');
    expect(block(":root[data-theme='dark']")['color-focus']).toBeUndefined();
    expect(tok(dark, 'color-focus')).toBe(tok(dark, 'color-focus-ring'));
  });
  it.each([
    ['ok', 'success'],
    ['ok-bg', 'success-bg'],
    ['er-bg', 'danger-bg'],
    ['wn-bg', 'warning-bg'],
  ])('Dark %s is an alias of %s (identical value, no second copy)', (legacy, semantic) => {
    expect(dark[`color-${legacy}`]).toBe(`var(--color-${semantic})`);
  });
});

describe('dark-mode pairs', () => {
  it.each([
    ['text', 'surface', 4.5],
    ['text-soft', 'surface', 4.5],
    ['danger', 'surface', 4.5],
    ['success', 'surface', 4.5],
    ['gold-ink', 'surface', 3],
    ['focus-ring', 'surface', 3],
  ])('%s on %s is at least %s:1', (fg, bg, min) => {
    expect(ratio(tok(dark, `color-${fg}`), tok(dark, `color-${bg}`))).toBeGreaterThanOrEqual(min);
  });
});

describe('development preview bar (always navy, in both themes)', () => {
  const panel: string = readFileSync('src/features/training/preview/TrainingPreview.module.css', 'utf8');
  it('keeps text and the accent label readable on its fixed navy background', () => {
    const bg = /\.panel \{[^}]*background:\s*(#[0-9a-f]{6})/i.exec(panel)![1];
    for (const t of [light, dark]) {
      expect(ratio(tok(t, 'color-frost-2'), bg)).toBeGreaterThanOrEqual(4.5);
      expect(ratio(tok(t, 'color-accent'), bg)).toBeGreaterThanOrEqual(4.5);
    }
  });
  it('selected state pairs the accent with its dark ink in both themes', () => {
    for (const t of [light, dark])
      expect(ratio(tok(t, 'color-on-accent-ink'), tok(t, 'color-accent'))).toBeGreaterThanOrEqual(4.5);
  });
});
