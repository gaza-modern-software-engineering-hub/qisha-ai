// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync } from 'node:fs';

/** Appearance rules jsdom cannot compute, read from the style sheets. */
const form: string = readFileSync('src/features/login/LoginForm.module.css', 'utf8');
const page: string = readFileSync('src/features/login/LoginPage.module.css', 'utf8');
const tokens: string = readFileSync('src/styles/tokens.css', 'utf8');

const rule = (css: string, selector: string) => {
  const start = css.indexOf(`\n${selector} {`);
  return start < 0 ? '' : css.slice(start, css.indexOf('}', start));
};

type Rgb = [number, number, number];
const hex = (value: string): Rgb =>
  [1, 3, 5].map((i) => parseInt(value.slice(i, i + 2), 16)) as unknown as Rgb;
const over = (top: Rgb, alpha: number, base: Rgb) =>
  base.map((c, i) => alpha * top[i] + (1 - alpha) * c) as unknown as Rgb;
const luminance = (rgb: Rgb) => {
  const [r, g, b] = rgb.map((c) =>
    c / 255 <= 0.03928 ? c / 255 / 12.92 : ((c / 255 + 0.055) / 1.055) ** 2.4,
  );
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const ratio = (a: Rgb, b: Rgb) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
};
const dark = tokens.slice(tokens.indexOf(":root[data-theme='dark']"));
const token = (name: string) =>
  hex(
    (new RegExp(`--${name}:\\s*(#[0-9a-f]{6})`, 'i').exec(dark) ??
      new RegExp(`--${name}:\\s*(#[0-9a-f]{6})`, 'i').exec(tokens))![1],
  );

describe('login appearance', () => {
  it('draws a dark-theme field boundary of at least 3:1 against the panel at its brightest', () => {
    // Lightest backdrop stop, the gold glow (behind the panel in RTL), the panel tint, then its white sheen.
    // The highlight that follows the pointer is not included.
    const backdrop = over([245, 195, 106], 0.22, hex('#2f4a99'));
    const panel = over([255, 255, 255], 0.14, over([31, 50, 112], 0.52, backdrop));
    const name = /:root\[data-theme='dark'\]\) \.control \{\s*--boundary: var\(--([\w-]+)\)/.exec(form)?.[1];
    expect(name).toBeDefined();
    expect(ratio(token(name!), panel)).toBeGreaterThanOrEqual(3);
    expect(rule(form, '.control')).toContain('border: 1.5px solid var(--boundary)');
  });

  it('uses a hover background for the password toggle that follows the theme', () => {
    const name = /background: var\(--([\w-]+)\)/.exec(rule(form, '.eye:hover'))![1];
    const link = (css: string) => hex(new RegExp('--color-link:\\s*(#[0-9a-f]{6})', 'i').exec(css)![1]);
    expect(ratio(link(dark), token(name))).toBeGreaterThanOrEqual(3);
  });

  it('keeps a focus outline for forced colours', () => {
    expect(rule(form, '.control:focus-within')).toContain('outline: 3px solid transparent');
  });

  it('centres safely, so a short viewport cannot clip the top of the form', () => {
    expect(rule(page, '.stage')).toContain('align-items: safe center');
  });
});
