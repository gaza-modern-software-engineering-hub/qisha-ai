import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider, type InitialEntry } from 'react-router';
import { createI18n } from '../i18n/i18n';
import { routes } from './routes';

const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const active = () => reply({ state: 'active', locale: 'en', csrf_token: 'current' });
const absent = () => reply({ code: 'unauthenticated' }, 401);

const request = vi.fn<typeof fetch>();
const HOME = 'You are signed in';

function renderAt(path: InitialEntry) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <I18nextProvider i18n={createI18n('en')}>
      <RouterProvider router={router} />
    </I18nextProvider>,
  );
  return router;
}

/** Focus moves in an effect, which can run after the heading is already in the document. */
const headingFocused = (options: { name: string; level?: number }) =>
  waitFor(() => expect(screen.getByRole('heading', options)).toHaveFocus());
const titled = (title: string) => waitFor(() => expect(document.title).toBe(title));

beforeEach(() => {
  document.title = '';
  window.localStorage.clear();
  request.mockReset();
  vi.stubGlobal('fetch', request);
});
afterEach(() => void vi.unstubAllGlobals());

describe('protected routes', () => {
  it('show nothing protected until the server confirms the session', async () => {
    let answer!: (r: Response) => void;
    request.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    renderAt('/app');
    expect(screen.getByRole('status')).toHaveTextContent('Checking your session…');
    await titled('QISHA — Checking your session…');
    expect(screen.queryByText(HOME)).toBeNull();
    answer(active());
    await titled('QISHA — You are signed in'); // set after the focus effect would have run
    expect(screen.getByRole('heading', { name: HOME })).not.toHaveFocus(); // first load
  });

  it.each([
    ['no session', absent],
    ['a session still pending verification', () => reply({ state: 'mfa_pending' })],
  ])('send a visitor with %s to sign in', async (_name, response) => {
    request.mockResolvedValueOnce(response());
    const router = renderAt('/app');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(screen.queryByText(HOME)).toBeNull();
    await headingFocused({ level: 1, name: 'Welcome back' });
  });

  it('stay closed when the session cannot be checked, and can be retried', async () => {
    request.mockResolvedValueOnce(reply({ code: 'unavailable' }, 503));
    const router = renderAt('/app');
    expect(await screen.findByRole('alert')).toHaveTextContent('Your session could not be checked.');
    expect(router.state.location.pathname).toBe('/app');
    expect(screen.queryByText(HOME)).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Session check failed' })).toBeInTheDocument();
    await titled('QISHA — Session check failed');

    const retry = screen.getByRole('button', { name: 'Try again' });
    let answer!: (r: Response) => void;
    request.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
    await userEvent.click(retry);
    expect(screen.getByRole('status')).toHaveTextContent('Checking your session…');
    await userEvent.click(retry); // ignored while a check is running
    expect(request).toHaveBeenCalledTimes(2);
    answer(reply({ code: 'unavailable' }, 503));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    await waitFor(() => expect(retry).toHaveFocus());

    request.mockResolvedValueOnce(active());
    await userEvent.click(retry);
    await headingFocused({ name: HOME });
  });

  it('check the session again on every visit', async () => {
    request.mockResolvedValueOnce(active());
    const router = renderAt('/app');
    await screen.findByRole('heading', { name: HOME });
    request.mockResolvedValueOnce(absent());
    await router.navigate('/app?again=1');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
  });
});

describe('sign-in and sign-out', () => {
  async function signIn(postState: string) {
    request
      .mockResolvedValueOnce(reply({ csrf_token: 'pre' }))
      .mockResolvedValueOnce(reply({ state: postState, locale: 'en', csrf_token: 'current' }))
      .mockImplementation(async () => active());
    await userEvent.type(await screen.findByLabelText(/^Institutional identifier/), 'INST-1');
    await userEvent.type(screen.getByLabelText(/^Password/), 'synthetic');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
  }

  it('returns to the protected page that was requested', async () => {
    request.mockResolvedValueOnce(absent());
    const router = renderAt('/app?view=1#part');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    await signIn('active');
    await headingFocused({ name: HOME });
    expect(router.state.location).toMatchObject({ search: '?view=1', hash: '#part' });
  });

  it.each([
    '/\\other.example/x',
    '/\t/other.example/x',
    '//other.example/x',
    '/.//other.example/x',
    'https://other.example/x',
    7,
  ])('ignores the return address %j', async (from) => {
    const router = renderAt({ pathname: '/login', state: { from } });
    await signIn('active');
    expect(await screen.findByRole('heading', { name: HOME })).toBeInTheDocument();
    expect(router.state.location).toMatchObject({ pathname: '/app', search: '', hash: '' });
  });

  it('returns to the requested page in browsers without URL.canParse', async () => {
    vi.stubGlobal(
      'URL',
      class extends URL {
        static override canParse = undefined as never;
      },
    );
    request.mockResolvedValueOnce(absent());
    const router = renderAt('/app?view=1');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    await signIn('active');
    await headingFocused({ name: HOME });
    expect(router.state.location.search).toBe('?view=1');
  });

  it('signs out a session that opens after the visitor has left the page', async () => {
    const router = renderAt('/login');
    let answer!: (r: Response) => void;
    request
      .mockResolvedValueOnce(reply({ csrf_token: 'pre' }))
      .mockReturnValueOnce(new Promise((resolve) => (answer = resolve)))
      .mockResolvedValueOnce(active())
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    await userEvent.type(await screen.findByLabelText(/^Institutional identifier/), 'INST-1');
    await userEvent.type(screen.getByLabelText(/^Password/), 'synthetic');
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    await waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    await router.navigate('/');
    await waitFor(() => expect(screen.queryByLabelText(/^Password/)).toBeNull());
    answer(active());
    await waitFor(() =>
      expect(request).toHaveBeenLastCalledWith(
        '/api/v1/session/logout',
        expect.objectContaining({ headers: { 'X-CSRF-Token': 'current' } }),
      ),
    );
    expect(router.state.location.pathname).toBe('/');
  });

  it('does not move focus on the first load of the login page', async () => {
    renderAt('/login');
    await titled('QISHA — Sign in');
    expect(screen.getByRole('heading', { level: 1 })).not.toHaveFocus();
  });

  it('completes a pending sign-in with an authenticator-app code', async () => {
    const router = renderAt('/login');
    await signIn('mfa_pending');
    await userEvent.type(await screen.findByLabelText('Verification code'), '123456{Enter}');
    await headingFocused({ name: HOME });
    expect(router.state.location.pathname).toBe('/app');
    expect(request).toHaveBeenCalledWith(
      '/api/v1/session/mfa',
      expect.objectContaining({ headers: expect.objectContaining({ 'X-CSRF-Token': 'current' }) }),
    );
    expect(JSON.stringify({ ...window.localStorage, ...window.sessionStorage })).not.toContain('current');
  });

  it('stays on the login page while verification is pending', async () => {
    const router = renderAt('/login');
    await signIn('mfa_pending');
    expect(await screen.findByText(/Additional verification is required/)).toBeInTheDocument();
    expect(router.state.location.pathname).toBe('/login');
  });

  it('signs out on the server before leaving, and stays if that fails', async () => {
    request.mockResolvedValueOnce(active());
    const router = renderAt('/app');
    const button = await screen.findByRole('button', { name: 'Sign out' });
    request.mockResolvedValueOnce(reply({ code: 'unavailable' }, 503));
    await userEvent.click(button);
    expect(await screen.findByRole('alert')).toHaveTextContent('You may still be signed in.');
    expect(router.state.location.pathname).toBe('/app');

    request.mockResolvedValueOnce(active()).mockResolvedValueOnce(new Response(null, { status: 204 }));
    await userEvent.click(button);
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(request.mock.lastCall?.[0]).toBe('/api/v1/session/logout');
    await headingFocused({ level: 1, name: 'Welcome back' });
  });
});

it('focuses the only level-one heading of the not-found page after client navigation', async () => {
  const router = renderAt('/');
  await router.navigate('/missing');
  await headingFocused({ level: 1, name: 'Page not found' });
});

it('marks the language of the language button on the public page', async () => {
  renderAt('/');
  const button = await screen.findByRole('button', { name: 'العربية' });
  expect(button).toHaveAttribute('lang', 'ar');
  await userEvent.click(button);
  expect(await screen.findByRole('button', { name: 'English' })).toHaveAttribute('lang', 'en');
});

it.each([
  ['/', 'QISHA frontend foundation'],
  ['/missing', 'QISHA — Page not found'],
])('titles the public page %s', async (path, title) => {
  renderAt(path);
  await titled(title);
});
