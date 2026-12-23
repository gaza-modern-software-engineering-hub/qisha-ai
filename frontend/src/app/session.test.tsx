import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { createI18n } from '../i18n/i18n';
import { routes } from './routes';

const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
const active = () => reply({ state: 'active', locale: 'en', csrf_token: 'current' });
const absent = () => reply({ code: 'unauthenticated' }, 401);

const request = vi.fn<typeof fetch>();
const HOME = 'You are signed in';

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <I18nextProvider i18n={createI18n('en')}>
      <RouterProvider router={router} />
    </I18nextProvider>,
  );
  return router;
}

beforeEach(() => {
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
    expect(screen.queryByText(HOME)).toBeNull();
    answer(active());
    expect(await screen.findByRole('heading', { name: HOME })).toBeInTheDocument();
  });

  it.each([
    ['no session', absent],
    ['a session still pending verification', () => reply({ state: 'mfa_pending' })],
  ])('send a visitor with %s to sign in', async (_name, response) => {
    request.mockResolvedValueOnce(response());
    const router = renderAt('/app');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    expect(screen.queryByText(HOME)).toBeNull();
  });

  it('stay closed when the session cannot be checked, and can be retried', async () => {
    request.mockResolvedValueOnce(reply({ code: 'unavailable' }, 503));
    const router = renderAt('/app');
    expect(await screen.findByRole('alert')).toHaveTextContent('Your session could not be checked.');
    expect(router.state.location.pathname).toBe('/app');
    expect(screen.queryByText(HOME)).toBeNull();
    request.mockResolvedValueOnce(active());
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: HOME })).toBeInTheDocument();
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
    const router = renderAt('/app?view=1');
    await waitFor(() => expect(router.state.location.pathname).toBe('/login'));
    await signIn('active');
    expect(await screen.findByRole('heading', { name: HOME })).toBeInTheDocument();
    expect(router.state.location.search).toBe('?view=1');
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
  });
});
