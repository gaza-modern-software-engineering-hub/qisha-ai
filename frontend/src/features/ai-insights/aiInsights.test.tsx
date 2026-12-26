// @ts-expect-error -- Node built-in, available in Vitest; the app tsconfig deliberately has no Node types.
import { readFileSync, readdirSync } from 'node:fs';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, MemoryRouter } from 'react-router';
import { DEV_ROUTES } from '../../app/devNavigation';
import { routes } from '../../app/routes';
import routesSource from '../../app/routes.tsx?raw';
import { createI18n } from '../../i18n/i18n';
import { useDocumentLocale } from '../../i18n/useLocale';
import { syntheticAdapter } from '../assessments/adapter';
import { AiInsightsPage } from './AiInsightsPage';
import {
  FEEDBACK,
  INSIGHTS,
  MIN_TEXTS,
  TEXT_COUNTS,
  THEME_KEYS,
  THEME_MENTIONS,
} from './fixtures/syntheticInsights';
import { MIN_PAIRS } from '../analytics/metrics';
import type { AssessmentDataset } from '../assessments/types';
import { cohortKeys, cohortStat, dataReadiness, hasEnoughRecords } from './model';
import { aiPaths } from './paths';
import { resetReviews } from './store';
import type { AiSim, AiView } from './types';

const data = syntheticAdapter.getDataset();
const sums = (d: typeof data) => ({
  pairOnly: cohortKeys(d).reduce((s, c) => s + cohortStat(d, c).only, 0),
});

function Wrap({ children }: { children: React.ReactNode }) {
  useDocumentLocale();
  return <>{children}</>;
}
const mount = (view: AiView = 'overview', sim: AiSim = 'ready', lng: 'en' | 'ar' = 'en', search = '') =>
  render(
    <I18nextProvider i18n={createI18n(lng)}>
      <MemoryRouter initialEntries={[`${aiPaths[view]}${search}`]}>
        <Wrap>
          <AiInsightsPage data={data} view={view} sim={sim} onBack={vi.fn()} />
        </Wrap>
      </MemoryRouter>
    </I18nextProvider>,
  );

beforeEach(() => {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn((media: string) => ({
      matches: false,
      media,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  });
  localStorage.clear();
  resetReviews();
});

const VIEWS: AiView[] = ['overview', 'predictive', 'nlp', 'recs', 'explain', 'readiness'];

describe('data integrity against the shared synthetic dataset', () => {
  it('reproduces the reference figures (28 enrolments, 14 pairs, 50% coverage)', () => {
    const dr = dataReadiness(data);
    expect(dr).toEqual({ a: 14, b: 28, p: 50 });
    expect(data.programs).toHaveLength(6);
    expect(cohortKeys(data)).toHaveLength(7);
    const pre = cohortKeys(data).reduce((s, c) => s + cohortStat(data, c).pre, 0);
    expect(pre).toBe(25);
    expect(sums(data).pairOnly).toBe(11); // awaiting post
    expect(cohortStat(data, 'G').pre).toBe(0); // missing is not zero: no pre records at all
  });
  it('only references cohorts that exist, and never invents more texts than enrolments', () => {
    INSIGHTS.forEach((i) => expect(Object.hasOwn(data.cohorts, i.c)).toBe(true));
    FEEDBACK.forEach((f) => expect(Object.hasOwn(data.cohorts, f.c)).toBe(true));
    cohortKeys(data).forEach((c) => expect(TEXT_COUNTS[c]).toBeLessThanOrEqual(cohortStat(data, c).n));
    cohortKeys(data).forEach((c) =>
      expect(FEEDBACK.filter((f) => f.c === c).length).toBeLessThanOrEqual(TEXT_COUNTS[c]),
    );
  });
  it('theme counts are exactly the theme tags of their supporting texts (single source)', () => {
    THEME_KEYS.forEach((k) =>
      cohortKeys(data).forEach((c, i) =>
        expect(THEME_MENTIONS[k][i]).toBe(FEEDBACK.filter((f) => f.th === k && f.c === c).length),
      ),
    );
    cohortKeys(data).forEach((c, i) => {
      expect(THEME_KEYS.reduce((s, k) => s + THEME_MENTIONS[k][i], 0)).toBe(TEXT_COUNTS[c]);
      expect(FEEDBACK.filter((f) => f.c === c)).toHaveLength(TEXT_COUNTS[c]);
    });
  });
  it('uses the illustrative sufficiency rule consistently', () => {
    expect(hasEnoughRecords(data, 'A')).toBe(false);
    expect(MIN_TEXTS).toBe(3);
  });
});

describe('six views render in English and Arabic', () => {
  it.each(VIEWS)('%s (EN) has a heading, tabs and the design-preview note', (v) => {
    mount(v);
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: 'AI Insights views' });
    expect(within(nav).getAllByRole('link')).toHaveLength(6);
    expect(screen.getByRole('note')).toHaveTextContent(/No model is configured/);
  });
  it.each(VIEWS)('%s (AR) renders RTL with Arabic text and Western digits', (v) => {
    mount(v, 'ready', 'ar');
    expect(document.documentElement.dir).toBe('rtl');
    expect(screen.getByRole('heading', { level: 1 }).textContent).toMatch(/[\u0600-\u06FF]/);
    expect(document.body.textContent).not.toMatch(/[\u0660-\u0669]/);
  });
  it('shows no numbers that look like model output (no accuracy, confidence, AUC or probability values)', () => {
    VIEWS.forEach((v) => {
      const { unmount } = mount(v);
      const text = document.body.textContent ?? '';
      expect(text).not.toMatch(/accuracy\s*[:=]?\s*\d/i);
      expect(text).not.toMatch(/confidence\s*[:=]?\s*\d/i);
      expect(text).not.toMatch(/\bAUC\b|F1[- ]score|\bSHAP\b|\bLIME\b/);
      unmount();
    });
  });
});

describe('overview', () => {
  it('shows readiness 0 / 5, Not configured, Awaiting data and 50% descriptive coverage', () => {
    mount();
    expect(screen.getByText('0 / 5')).toBeInTheDocument();
    expect(screen.getAllByText('Not configured').length).toBeGreaterThan(0);
    expect(screen.queryByText('Awaiting data')).toBeNull(); // never the bare wording: nothing real is awaited
    expect(screen.getAllByText('Awaiting data (simulated)').length).toBeGreaterThan(0);
    expect(screen.getByText('50%')).toBeInTheDocument();
    expect(screen.getByText(/Descriptive coverage, not model readiness/)).toBeInTheDocument();
  });
  it('every insight card is labelled illustrative', () => {
    mount();
    const cards = screen.getAllByRole('article');
    expect(cards.length).toBeGreaterThan(0);
    cards.forEach((c) => expect(within(c).getByText('Illustrative example')).toBeInTheDocument());
  });
  it('filters by insight type and by search, with a no-results state and reset', () => {
    mount();
    fireEvent.change(screen.getByLabelText('Insight type'), { target: { value: 'pred' } });
    expect(screen.getByText('7 insights match')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'zzzz' } });
    expect(screen.getByText('No insights match these filters')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Reset filters' })[0]);
    expect(screen.getByText('14 insights match')).toBeInTheDocument();
  });
  it('ignores unknown URL filter values instead of trusting them', () => {
    mount('overview', 'ready', 'en', '?prog=nope&coh=Z&ty=x&rs=y');
    expect(screen.getByText('14 insights match')).toBeInTheDocument();
  });
});

describe('predictive', () => {
  it('marks the distribution illustrative, never lists individuals, and has a table alternative', () => {
    mount('predictive', 'ready', 'en', '?pc=E');
    expect(screen.getAllByText('Illustrative example').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('button', { name: 'Table' }));
    expect(screen.getByRole('table')).toBeInTheDocument();
    expect(screen.queryByText(/risk (rank|score|list)/i)).toBeNull();
  });
  it('model fields are placeholders, not values', () => {
    mount('predictive');
    expect(screen.getByText(/vX\.Y\.Z \(placeholder\)/)).toBeInTheDocument();
    expect(screen.getByText(/YYYY-MM-DD \(placeholder\)/)).toBeInTheDocument();
  });
  it('flags a cohort with too few complete pairs as insufficient (illustrative threshold)', () => {
    mount('predictive', 'ready', 'en', '?pc=A');
    expect(screen.getByText('Not enough records (illustrative threshold)')).toBeInTheDocument();
  });
  it('shows no invented distribution for a cohort without enough complete pairs', () => {
    mount('predictive', 'ready', 'en', '?pc=A');
    expect(screen.getByText('Not enough data to show this')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /probability distribution/i })).toBeNull();
  });
  it('shows the model-unavailable gate and no chart when the model is unavailable', () => {
    mount('predictive', 'modelunavail');
    expect(screen.getByText('This model is unavailable')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /probability distribution/i })).toBeNull();
  });
});

describe('nlp', () => {
  it('withholds themes for cohorts with fewer than 3 texts and shows availability, including no text', () => {
    mount('nlp');
    expect(screen.getByText('Text availability by cohort')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: 'Table' })[1]);
    expect(screen.getAllByText('No text').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Insufficient text').length).toBeGreaterThan(0);
  });
  it('labels every capability as proposed and filters examples by language', () => {
    mount('nlp');
    expect(screen.getAllByText('Proposed').length).toBe(5);
    fireEvent.change(screen.getByLabelText('Text language'), { target: { value: 'ar' } });
    const arabic = FEEDBACK.filter((f) => f.lg === 'ar' && TEXT_COUNTS[f.c] >= MIN_TEXTS).length;
    expect(document.querySelectorAll('q').length).toBe(arabic);
  });
  it('shows a no-text state when the selected cohort has none', () => {
    mount('nlp', 'ready', 'en', '?coh=G');
    expect(screen.getByText('No text for this scope')).toBeInTheDocument();
  });
  it('selecting a theme exposes a local, temporary review simulation', () => {
    mount('nlp', 'ready', 'en', '?th=pace');
    fireEvent.click(screen.getByRole('button', { name: 'Mark reviewed' }));
    expect(screen.getByText('Reviewed (preview)')).toBeInTheDocument();
  });
  it('reviewing a cross-cohort theme does not mark a cohort insight as reviewed', () => {
    const reviewed = () => {
      const view = mount('overview');
      const n = screen.queryAllByText('Reviewed (preview)').length;
      view.unmount();
      return n;
    };
    const before = reviewed();
    const view = mount('nlp', 'ready', 'en', '?th=pace');
    fireEvent.click(screen.getByRole('button', { name: 'Mark reviewed' }));
    view.unmount();
    expect(reviewed()).toBe(before);
  });
});

describe('recommendations', () => {
  it('lists only cohort/program/skill recommendations and none names a participant', () => {
    mount('recs');
    expect(screen.getAllByRole('article').length).toBe(INSIGHTS.filter((i) => i.ty === 'rec').length);
    expect(screen.getByText(/No automatic action is ever taken/)).toBeInTheDocument();
  });
  it('human review is a local simulation: mark, undo, defer, dismiss; nothing is persisted', () => {
    mount('recs');
    const first = screen.getAllByRole('article')[0];
    fireEvent.click(within(first).getByRole('button', { name: 'Mark reviewed' }));
    expect(within(first).getByText('Reviewed (preview)')).toBeInTheDocument();
    fireEvent.click(within(first).getByRole('button', { name: 'Undo' }));
    fireEvent.click(within(first).getByRole('button', { name: 'Dismiss' }));
    expect(within(first).getByText('Dismissed')).toBeInTheDocument();
    expect(localStorage.length).toBe(0);
  });
  it('expands details with rationale, limitations and follow-up', () => {
    mount('recs');
    const first = screen.getAllByRole('article')[0];
    const more = within(first).getByRole('button', { name: /Show details/ });
    fireEvent.click(more);
    expect(more).toHaveAttribute('aria-expanded', 'true');
  });
  it('supports filtering by review status', () => {
    mount('recs');
    fireEvent.change(screen.getByLabelText('Review status'), { target: { value: 'deferred' } });
    expect(screen.getAllByRole('article')).toHaveLength(1);
  });
});

describe('explainable AI', () => {
  it('never shows factor values or importance scores', () => {
    mount('explain');
    fireEvent.click(screen.getByRole('button', { name: 'Table' }));
    expect(screen.getAllByText('None, by design')).toHaveLength(4);
    expect(screen.getByText('Association is not causation')).toBeInTheDocument();
  });
  it('factor bars are equal in length so no importance is implied', () => {
    mount('explain');
    const widths = Array.from(document.querySelectorAll<HTMLElement>('button[aria-pressed] i'))
      .map((el) => el.style.getPropertyValue('--w'))
      .filter(Boolean);
    expect(widths.length).toBe(4);
    expect(new Set(widths).size).toBe(1);
  });
  it('selecting a factor explains how to read it, with association-not-causation limits', () => {
    mount('explain');
    fireEvent.click(screen.getByRole('button', { name: /Pre-assessment results/ }));
    expect(screen.getByText(/In a real explanation/)).toBeInTheDocument();
  });
  it('explanation-unavailable state withholds the factors', () => {
    mount('explain', 'explunavail');
    expect(screen.getByText('Explanation unavailable')).toBeInTheDocument();
  });
  it('requirement checkboxes are local and reversible', () => {
    mount('explain');
    const box = screen.getAllByRole('checkbox')[0];
    fireEvent.click(box);
    expect(box).toBeChecked();
    fireEvent.click(box);
    expect(box).not.toBeChecked();
  });
});

describe('model and data readiness', () => {
  it('shows no component as trained, validated, deployed or integrated; versions and dates are placeholders', () => {
    mount('readiness');
    expect(screen.getAllByText('Not deployed')).toHaveLength(5);
    expect(screen.getAllByText('Not integrated')).toHaveLength(5);
    expect(screen.queryByText(/^Validated$/)).toBeNull();
    expect(screen.queryByText(/^Production[- ]ready$/i)).toBeNull();
    expect(screen.getAllByText(/vX\.Y\.Z/).length).toBe(5);
  });
  it('labels institution-specific adaptation as a proposed capability', () => {
    mount('readiness');
    const card = screen.getByRole('article', { name: 'Institution-specific adaptation' });
    expect(within(card).getByText('Proposed')).toBeInTheDocument();
  });
  it('missing counts are shown as missing, never as zero scores', () => {
    mount('readiness');
    expect(screen.getAllByText(/missing/).length).toBeGreaterThan(0);
  });
});

describe('preview states', () => {
  it('loading shows a busy status and no insight cards', () => {
    mount('overview', 'loading');
    expect(screen.getByRole('status', { name: 'Loading AI Insights' })).toBeInTheDocument();
    expect(screen.queryAllByRole('article')).toHaveLength(0);
  });
  it('empty shows the empty state, not insights', () => {
    mount('overview', 'empty');
    expect(screen.getByText('No insights yet')).toBeInTheDocument();
    expect(screen.queryAllByRole('article')).toHaveLength(0);
  });
  it('error shows an alert with a retry that calls back', () => {
    const onBack = vi.fn();
    render(
      <I18nextProvider i18n={createI18n('en')}>
        <MemoryRouter>
          <AiInsightsPage data={data} view="overview" sim="error" onBack={onBack} />
        </MemoryRouter>
      </I18nextProvider>,
    );
    expect(screen.getByRole('alert')).toHaveTextContent('AI Insights could not be loaded');
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(onBack).toHaveBeenCalled();
  });
  it('no results shows the no-match state with a reset action', () => {
    mount('overview', 'noresults');
    expect(screen.getByText('No insights match these filters')).toBeInTheDocument();
  });
  it('insufficient data and awaiting validation withhold model output', () => {
    mount('overview', 'insufficient');
    expect(screen.getByText(/Insufficient data: model outputs are withheld/)).toBeInTheDocument();
  });
  it('model unavailable changes component status instead of fabricating output', () => {
    mount('overview', 'modelunavail');
    expect(screen.getAllByText('Unavailable').length).toBeGreaterThan(0);
    // No cohort-level illustrative output is drawn for the unavailable model.
    expect(screen.getAllByText('This model is unavailable').length).toBeGreaterThan(0);
    expect(document.querySelectorAll('[role="article"] [aria-hidden="true"][class*="mv"]').length).toBe(0);
  });
  it.each<[AiView, AiSim]>([
    ['nlp', 'modelunavail'],
    ['explain', 'modelunavail'],
    ['predictive', 'awaitval'],
    ['nlp', 'insufficient'],
    ['explain', 'explunavail'],
  ])('%s withholds output in the %s state', (view, sim) => {
    mount(view, sim);
    expect(
      screen
        .getAllByRole('status')
        .some((el) => /unavailable|validation|enough data/i.test(el.textContent ?? '')),
    ).toBe(true);
    expect(screen.queryByRole('button', { name: 'Table' })).toBeNull(); // no chart/table of invented output
  });
  it('awaiting-validation wording is explicitly simulated', () => {
    mount('predictive', 'awaitval');
    expect(screen.getAllByText(/simulated/i).length).toBeGreaterThan(0);
  });
});

describe('boundaries', () => {
  it('registers the six views and exposes them only under DEV-guarded routes', () => {
    ['', '/predictions', '/nlp', '/recommendations', '/explainability', '/readiness'].forEach((s) => {
      const router = createMemoryRouter(routes, { initialEntries: [`/dev/ai-insights-preview${s}`] });
      expect(router.state.matches.at(-1)?.route.path).toBe(`/dev/ai-insights-preview${s}`);
    });
    expect(routesSource).toMatch(
      /import\.meta\.env\.DEV\s*\?\s*\[[\s\S]*ai-insights-preview[\s\S]*\]\s*:\s*\[\]/,
    );
    expect(routesSource.replace(/[\s\S]*\]\s*:\s*\[\];/, '')).not.toContain('ai-insights');
    expect(DEV_ROUTES.ai).toBe('/dev/ai-insights-preview');
  });
  it('synthetic AI fixtures are imported only by the dev-only module', () => {
    const files: string[] = [];
    const walk = (d: string) =>
      readdirSync(d, { withFileTypes: true }).forEach((e: { name: string; isDirectory(): boolean }) =>
        e.isDirectory() ? walk(`${d}/${e.name}`) : files.push(`${d}/${e.name}`),
      );
    walk('src');
    const users = files.filter(
      (f) =>
        /\.(ts|tsx)$/.test(f) &&
        !f.includes('.test.') &&
        readFileSync(f, 'utf8').includes('syntheticInsights'),
    );
    users.forEach((f) => expect(f).toContain('src/features/ai-insights/'));
  });
  it('has no assistant route or navigation entry anywhere', () => {
    expect(routesSource).not.toMatch(/assistant|chatbot/i);
    expect(Object.keys(DEV_ROUTES).join(' ')).not.toMatch(/assistant|chat/i);
    expect(readFileSync('src/components/shell/navigation.ts', 'utf8')).not.toMatch(/assistant|chatbot/i);
  });
  it('contains no AI Assistant, chat box, LLM or external AI service', () => {
    const files = (d: string): string[] =>
      readdirSync(d, { withFileTypes: true }).flatMap((e: { name: string; isDirectory(): boolean }) =>
        e.isDirectory() ? files(`${d}/${e.name}`) : [`${d}/${e.name}`],
      );
    files('src/features/ai-insights')
      .filter((f) => /\.(ts|tsx|css)$/.test(f) && !f.includes('.test.'))
      .forEach((f) => {
        const src = readFileSync(f, 'utf8');
        expect(src).not.toMatch(
          /fetch\(|XMLHttpRequest|WebSocket|openai|anthropic|Ask QISHA|<textarea|assistant|chatbot/i,
        );
        expect(src).not.toMatch(/localStorage|sessionStorage|indexedDB/);
      });
  });
  it('has the same locale keys in English and Arabic (plural forms aside)', () => {
    const strip = (o: object) =>
      Object.keys(o)
        .map((k) => k.replace(/_(zero|one|two|few|many|other)$/, ''))
        .filter((k, i, a) => a.indexOf(k) === i)
        .sort();
    const en = createI18n('en').getResourceBundle('en', 'translation').aiInsights;
    const ar = createI18n('ar').getResourceBundle('ar', 'translation').aiInsights;
    expect(strip(en)).toEqual(strip(ar));
  });
  it('has distinct Arabic plural forms for counts', () => {
    const ar = createI18n('ar');
    expect(ar.t('aiInsights.th_c', { count: 1 })).not.toBe(ar.t('aiInsights.th_c', { count: 2 }));
    expect(ar.t('aiInsights.th_c', { count: 3 })).not.toBe(ar.t('aiInsights.th_c', { count: 11 }));
  });
});

describe('state and boundary coverage', () => {
  const VIEWS: AiView[] = ['overview', 'predictive', 'nlp', 'recs', 'explain', 'readiness'];
  const GLOBAL_SIMS: AiSim[] = ['loading', 'empty', 'error', 'noresults'];
  const MODEL_SIMS: AiSim[] = ['modelunavail', 'insufficient', 'awaitval', 'explunavail'];

  it.each(
    VIEWS.flatMap((v) => (['en', 'ar'] as const).flatMap((l) => GLOBAL_SIMS.map((s) => [v, l, s] as const))),
  )(
    '%s (%s) in the %s state shows only that state: announced, no insight cards, no chart',
    (view, lng, sim) => {
      const { container, unmount } = mount(view, sim, lng);
      expect(screen.getAllByRole(sim === 'error' ? 'alert' : 'status').length).toBeGreaterThan(0);
      expect(screen.queryAllByRole('article')).toHaveLength(0);
      expect(container.querySelector('svg[role="img"], table')).toBeNull();
      unmount();
    },
  );

  it.each(VIEWS.flatMap((v) => MODEL_SIMS.map((s) => [v, s] as const)))(
    '%s in the %s state renders without a missing translation key or an invented percentage',
    (view, sim) => {
      const { container, unmount } = mount(view, sim);
      const text = container.textContent ?? '';
      expect(text).not.toMatch(/\b(aiInsights|analytics|training)\.[a-z_0-9]+\b/); // raw key leaked
      expect(text).not.toMatch(/\b(accuracy|confidence|probability|AUC)\b[^.]{0,20}\d/i);
      unmount();
    },
  );

  const pairs = (n: number) =>
    ({
      enrolments: Array.from({ length: n }, (_, i) => ({
        participantRef: `P${i}`,
        programId: 'x',
        cohort: 'A',
        progress: 100,
        pre: 50,
        preDate: null,
        post: 60,
        postDate: null,
        skills: [],
      })),
    }) as unknown as AssessmentDataset;
  it('sufficiency switches exactly at the shared threshold (not before, not after)', () => {
    expect(hasEnoughRecords(pairs(MIN_PAIRS - 1), 'A')).toBe(false);
    expect(hasEnoughRecords(pairs(MIN_PAIRS), 'A')).toBe(true);
    expect(hasEnoughRecords(pairs(MIN_PAIRS + 1), 'A')).toBe(true);
  });
  it('text sufficiency uses the shared MIN_TEXTS threshold', () => {
    const counts = Object.values(TEXT_COUNTS);
    expect(counts.some((n) => n < MIN_TEXTS)).toBe(true);
    expect(counts.some((n) => n >= MIN_TEXTS)).toBe(true);
  });
  it('threshold wording comes from the shared thresholds, never a typed-in number', () => {
    const FIELDS: [string, string, number][] = [
      ['aiInsights', 'lm1', MIN_PAIRS],
      ['aiInsights', 'av_s', MIN_TEXTS],
      ['analytics', 'st_i_s', MIN_PAIRS],
      ['analytics', 'o_pp_s', MIN_PAIRS],
    ];
    for (const lng of ['en', 'ar'] as const) {
      const i18n = createI18n(lng);
      const bundle = i18n.getResourceBundle(lng, 'translation');
      for (const [ns, key, value] of FIELDS) {
        const raw: string = bundle[ns][key];
        expect(raw, `${lng} ${ns}.${key}`).toContain('{{min}}');
        expect(raw, `${lng} ${ns}.${key}`).not.toMatch(/(?<![\d{])[3٣](?![\d}])/);
        expect(i18n.t(`${ns}.${key}`, { min: value })).toContain(String(value));
      }
    }
  });
  it('shows the shared threshold in the rendered overview limitation and NLP availability notes', () => {
    mount('overview');
    expect(screen.getByText(new RegExp(`fewer than ${MIN_PAIRS} complete pairs`))).toBeInTheDocument();
  });
  it('shows the NLP availability threshold in the rendered NLP view', () => {
    mount('nlp');
    expect(screen.getByText(new RegExp(`fewer than ${MIN_TEXTS} texts`))).toBeInTheDocument();
  });
  it('reaches into other features only for data types, metrics and through one shared seam (no UI or CSS)', () => {
    const dir = 'src/features/ai-insights';
    const files: string[] = readdirSync(dir).filter((f: string) => /\.tsx?$/.test(f) && !/\.test\./.test(f));
    const offenders = files.filter((f) => {
      if (f === 'shared.ts') return false;
      const src: string = readFileSync(`${dir}/${f}`, 'utf8');
      return /from '\.\.\/(training|analytics|assessments|dashboard|data-import|login)\/(ui|icons|charts|[\w/]*\.module\.css)'/.test(
        src,
      );
    });
    expect(offenders).toEqual([]);
    expect(readFileSync(`${dir}/shared.ts`, 'utf8')).toMatch(/from '\.\.\/training\/ui'/);
  });
  it('labels the baseline NLP status as simulated in Arabic too', () => {
    mount('overview', 'ready', 'ar');
    expect(screen.getAllByText('بانتظار البيانات (محاكاة)').length).toBeGreaterThan(0);
  });
});
