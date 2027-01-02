import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { routes } from '../../app/routes';
import { createI18n, LOCALE_STORAGE_KEY } from '../../i18n/i18n';
import LoginPage from './LoginPage';
import type { Authenticator } from './types';

// Synthetic credential generated per run; no credential literal is stored in the repository.
const SECRET = `synthetic-${globalThis.crypto.randomUUID()}`;
const IDENT = 'INST-424242';

function renderLogin(authenticate?: Authenticator, onSuccess?: () => void) {
  const i18n = createI18n('en');
  render(
    <I18nextProvider i18n={i18n}>
      <LoginPage authenticate={authenticate} onSuccess={onSuccess} />
    </I18nextProvider>,
  );
  return i18n;
}

function renderRoute(path = '/login') {
  const i18n = createI18n('en');
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <I18nextProvider i18n={i18n}>
      <RouterProvider router={router} />
    </I18nextProvider>,
  );
  return { i18n, router };
}

const idField = () => screen.getByLabelText(/^Institutional identifier/);
const pwField = () => screen.getByLabelText(/^Password/);
const submit = () => screen.getByRole('button', { name: /sign in|verifying/i });

async function fillAndSubmit(user: ReturnType<typeof userEvent.setup>) {
  await user.type(idField(), IDENT);
  await user.type(pwField(), SECRET);
  await user.click(submit());
}

beforeEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe('Login rendering', () => {
  it('renders the panel, official logo and empty inputs without preview controls', () => {
    renderLogin();
    expect(screen.getByRole('heading', { level: 1, name: 'Welcome back' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: 'QISHA' })).toHaveAttribute(
      'src',
      expect.stringContaining('qisha-logo'),
    );
    expect(idField()).toHaveValue('');
    expect(pwField()).toHaveValue('');
    expect(pwField()).toHaveAttribute('type', 'password');
    expect(screen.queryByText(/dev preview/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^(idle|error|loading|success)$/i })).not.toBeInTheDocument();
  });

  it('keeps remember-me and help inert until requirements are confirmed', () => {
    renderLogin();
    expect(screen.getByRole('checkbox', { name: 'Remember this device' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Need help?' })).toBeDisabled();
  });

  it('labels the synthetic analytics with text alternatives', () => {
    renderLogin();
    expect(screen.getByRole('group', { name: 'Synthetic dashboard preview' })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Illustrative bar chart, synthetic data/ })).toBeInTheDocument();
    expect(screen.getByRole('img', { name: /Illustrative trend line, synthetic data/ })).toBeInTheDocument();
    expect(screen.getAllByText('Synthetic data').length).toBeGreaterThan(0);
  });
});

describe('Validation', () => {
  it('shows localized messages for empty fields and focuses the first invalid one', async () => {
    const authenticate = vi.fn<Authenticator>();
    renderLogin(authenticate);
    const user = userEvent.setup();
    await user.click(submit());
    expect(authenticate).not.toHaveBeenCalled();
    expect(idField()).toHaveAttribute('aria-invalid', 'true');
    expect(pwField()).toHaveAttribute('aria-invalid', 'true');
    expect(idField()).toHaveAccessibleDescription('Enter your institutional identifier.');
    expect(pwField()).toHaveAccessibleDescription('Enter your password.');
    expect(idField()).toHaveFocus();
  });

  it('focuses the password when only the password is missing, and clears errors on input', async () => {
    renderLogin(vi.fn<Authenticator>());
    const user = userEvent.setup();
    await user.type(idField(), IDENT);
    await user.click(submit());
    expect(pwField()).toHaveFocus();
    expect(idField()).not.toHaveAttribute('aria-invalid');
    await user.type(pwField(), 'x');
    expect(pwField()).not.toHaveAttribute('aria-invalid');
  });

  it('treats a whitespace-only identifier as empty', async () => {
    const authenticate = vi.fn<Authenticator>();
    renderLogin(authenticate);
    const user = userEvent.setup();
    await user.type(idField(), '   ');
    await user.type(pwField(), 'x');
    await user.click(submit());
    expect(authenticate).not.toHaveBeenCalled();
    expect(idField()).toHaveFocus();
  });

  it('localizes validation messages in Arabic', async () => {
    const { i18n } = renderRoute();
    await act(() => i18n.changeLanguage('ar'));
    await userEvent.click(screen.getByRole('button', { name: 'تسجيل الدخول' }));
    expect(await screen.findByText('أدخل المعرّف المؤسسي.')).toBeInTheDocument();
    expect(screen.getAllByText('أدخل كلمة المرور.')).toHaveLength(2); // visible message + sr-only live announcement
  });
});

describe('Password visibility', () => {
  it('toggles with changing Show/Hide labels, no aria-pressed, and keeps the input focused', async () => {
    renderLogin();
    const user = userEvent.setup();
    const toggle = screen.getByRole('button', { name: 'Show password' });
    expect(toggle).not.toHaveAttribute('aria-pressed');
    expect(toggle).toHaveAttribute('aria-controls', pwField().id);
    await user.click(toggle);
    expect(pwField()).toHaveAttribute('type', 'text');
    expect(pwField()).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Hide password' })).not.toHaveAttribute('aria-pressed');
    await user.click(screen.getByRole('button', { name: 'Hide password' }));
    expect(pwField()).toHaveAttribute('type', 'password');
  });

  it('is reachable by keyboard in the designed order', async () => {
    renderLogin();
    const user = userEvent.setup();
    await user.tab();
    expect(screen.getByRole('button', { name: /Appearance|المظهر/ })).toHaveFocus(); // Phase 09 global control
    await user.tab();
    expect(screen.getByRole('button', { name: 'العربية' })).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'English' })).toHaveFocus();
    await user.tab();
    expect(idField()).toHaveFocus();
    await user.tab();
    expect(pwField()).toHaveFocus();
    await user.tab();
    expect(screen.getByRole('button', { name: 'Show password' })).toHaveFocus();
    await user.tab();
    expect(submit()).toHaveFocus(); // inert remember-me / help are skipped
  });
});

describe('Language switching', () => {
  it('switches Arabic -> RTL and back to English -> LTR, and persists the choice', async () => {
    const { i18n } = renderRoute();
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'العربية' }));
    await waitFor(() => expect(document.documentElement.dir).toBe('rtl'));
    expect(document.documentElement.lang).toBe('ar');
    expect(screen.getByRole('heading', { level: 1, name: 'أهلًا بعودتك' })).toBeInTheDocument();
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('ar');
    expect(createI18n().language).toBe('ar'); // a new session restores it

    await user.click(screen.getByRole('button', { name: 'English' }));
    await waitFor(() => expect(document.documentElement.dir).toBe('ltr'));
    expect(screen.getByRole('heading', { level: 1, name: 'Welcome back' })).toBeInTheDocument();
    expect(window.localStorage.getItem(LOCALE_STORAGE_KEY)).toBe('en');
    expect(i18n.language).toBe('en');
  });

  it('does not clear typed values when the language changes', async () => {
    renderRoute();
    const user = userEvent.setup();
    await user.type(idField(), IDENT);
    await user.click(screen.getByRole('button', { name: 'العربية' }));
    await waitFor(() => expect(document.documentElement.lang).toBe('ar'));
    expect(screen.getByLabelText(/^المعرّف المؤسسي/)).toHaveValue(IDENT);
  });
});

describe('Submission states', () => {
  it('shows loading while pending, blocks duplicate submits, then the accessible generic failure', async () => {
    let reject!: (e: Error) => void;
    const authenticate = vi.fn<Authenticator>(() => new Promise<void>((_, r) => (reject = r)));
    renderLogin(authenticate);
    const user = userEvent.setup();
    await fillAndSubmit(user);

    expect(await screen.findAllByText('Verifying…')).not.toHaveLength(0);
    expect(submit()).toHaveAttribute('aria-disabled', 'true');
    await user.click(submit());
    await user.click(submit());
    await user.type(pwField(), '{Enter}');
    expect(authenticate).toHaveBeenCalledTimes(1);

    await act(async () => reject(new Error('nope')));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('We couldn’t sign you in. Check your details and try again.');
    expect(alert).not.toHaveTextContent(/password|identifier/i); // does not reveal which field failed
    expect(submit()).not.toHaveAttribute('aria-disabled');
    expect(idField()).toHaveValue(IDENT); // allows a retry
  });

  it('calls onSuccess only when the authenticator resolves', async () => {
    const onSuccess = vi.fn();
    renderLogin(() => Promise.resolve(), onSuccess);
    await fillAndSubmit(userEvent.setup());
    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
  });
});

describe('Authentication boundary', () => {
  it('product route fails closed for any credentials and never navigates', async () => {
    const { router } = renderRoute('/login');
    await fillAndSubmit(userEvent.setup());
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
  });

  it('does not navigate even when an injected authenticator succeeds', async () => {
    const i18n = createI18n('en');
    const router = createMemoryRouter(
      [{ path: '/login', element: <LoginPage authenticate={() => Promise.resolve()} /> }],
      { initialEntries: ['/login'] },
    );
    render(
      <I18nextProvider i18n={i18n}>
        <RouterProvider router={router} />
      </I18nextProvider>,
    );
    await fillAndSubmit(userEvent.setup());
    await act(async () => {});
    expect(router.state.location.pathname).toBe('/login');
  });

  it('never persists or logs credentials and creates no token or session', async () => {
    const spies = (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) =>
      vi.spyOn(console, m).mockImplementation(() => {}),
    );
    renderRoute('/login');
    await fillAndSubmit(userEvent.setup());
    await screen.findByRole('alert');

    const stored = JSON.stringify({
      ...window.localStorage,
      ...window.sessionStorage,
      cookie: document.cookie,
    });
    expect(stored).not.toContain(SECRET);
    expect(stored).not.toContain(IDENT);
    expect(Object.keys(window.sessionStorage)).toHaveLength(0);
    expect(document.cookie).toBe('');
    expect(Object.keys(window.localStorage).every((k) => k === LOCALE_STORAGE_KEY)).toBe(true);
    const logged = JSON.stringify(spies.flatMap((s) => s.mock.calls));
    expect(logged).not.toContain(SECRET);
    expect(logged).not.toContain(IDENT);
    spies.forEach((s) => s.mockRestore());
  });

  it('has no dev preview route entry in the product navigation', () => {
    renderRoute('/login');
    expect(screen.queryByText(/dev preview/i)).not.toBeInTheDocument();
  });
});

it('keeps server pending MFA separate from success and clears the submitted password', async () => {
  const success = vi.fn();
  renderLogin(async () => 'mfa_pending', success);
  const user = userEvent.setup();
  await user.type(idField(), IDENT);
  await user.type(pwField(), SECRET);
  await user.click(submit());
  expect(
    await screen.findByText('Additional verification is required. Sign-in is not complete.'),
  ).toBeVisible();
  expect(success).not.toHaveBeenCalled();
  expect(pwField()).toHaveValue('');
});
