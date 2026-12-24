import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createI18n, type Locale } from '../../i18n/i18n';
import LoginPage from './LoginPage';
import { SessionTransportError, type SessionFailure } from './sessionTransport';
import type { Authenticator, PendingVerification } from './types';

const CREDENTIALS_TEXT = /Check your details|تحقّق من بياناتك/;

async function submitWith(authenticate: Authenticator, locale: Locale = 'en', onSuccess?: () => void) {
  const { container, unmount } = render(
    <I18nextProvider i18n={createI18n(locale)}>
      <LoginPage authenticate={authenticate} onSuccess={onSuccess} />
    </I18nextProvider>,
  );
  const inputs = container.querySelectorAll<HTMLInputElement>('form input[required]');
  inputs[0].value = 'INST-1';
  inputs[1].value = `synthetic-${globalThis.crypto.randomUUID()}`;
  const form = container.querySelector('form')!;
  const submit = () => act(async () => void fireEvent.submit(form));
  await submit();
  return { submit, unmount, button: container.querySelector('button[type=submit]')! };
}
const failing = (kind: SessionFailure, seconds?: number) =>
  vi.fn(() => Promise.reject<undefined>(new SessionTransportError(kind, seconds)));

beforeEach(() => window.localStorage.clear());

describe('Login failure messages', () => {
  it.each([
    ['rate_limited', 'en', 'Too many sign-in attempts. Wait before you try again.'],
    ['rate_limited', 'ar', 'محاولات كثيرة لتسجيل الدخول. انتظر قبل المحاولة مرة أخرى.'],
    ['unavailable', 'en', 'The sign-in service is unavailable. This does not mean your details are wrong.'],
    ['unavailable', 'ar', 'خدمة تسجيل الدخول غير متاحة. هذا لا يعني أن بياناتك خاطئة.'],
    ['unexpected', 'en', 'Sign-in could not be completed. Try again.'],
    ['unauthenticated', 'ar', 'لم يكتمل تسجيل الدخول. حاول مرة أخرى.'],
    ['unconfirmed', 'en', 'Sign-in could not be confirmed. You may be signed in on this device.'],
    ['unconfirmed', 'ar', 'تعذّر تأكيد تسجيل الدخول. ربما تكون مسجّل الدخول على هذا الجهاز.'],
  ] as const)('does not blame the credentials for %s (%s)', async (kind, locale, text) => {
    await submitWith(failing(kind), locale);
    expect(screen.getByRole('alert')).toHaveTextContent(text);
    expect(screen.getByRole('alert')).not.toHaveTextContent(CREDENTIALS_TEXT);
  });

  it('keeps the generic message for rejected credentials', async () => {
    await submitWith(failing('credentials'));
    expect(screen.getByRole('alert')).toHaveTextContent(CREDENTIALS_TEXT);
  });
});

describe('Retry-After', () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());

  it('blocks sign-in until the delay has passed, then says it can be retried', async () => {
    const authenticate = failing('rate_limited', 30);
    const { submit, button } = await submitWith(authenticate);
    const status = screen.getByRole('status'); // present before the message, so it is announced
    expect(screen.getByRole('alert')).toHaveTextContent('Waiting time: 30 seconds.');
    expect(button).toHaveAttribute('aria-disabled', 'true');

    await act(() => vi.advanceTimersByTimeAsync(29_000));
    await submit();
    expect(authenticate).toHaveBeenCalledTimes(1);

    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('status')).toBe(status);
    expect(status).toHaveTextContent('You can try to sign in again now.');
    expect(button).not.toHaveAttribute('aria-disabled');
    await submit();
    expect(authenticate).toHaveBeenCalledTimes(2);
  });

  it('shows long delays in minutes, rounded up, in Arabic with Western digits', async () => {
    await submitWith(failing('unavailable', 241), 'ar');
    expect(screen.getByRole('alert')).toHaveTextContent('مدة الانتظار: 5 دقائق.');
  });

  it('honours a delay longer than one browser timer can hold', async () => {
    const authenticate = failing('rate_limited', 3_000_000);
    const { submit } = await submitWith(authenticate);
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    await submit();
    expect(authenticate).toHaveBeenCalledTimes(1);
  });
});

describe('After sign-in', () => {
  it('never blames the credentials when opening the next page fails', async () => {
    const report = vi.fn();
    vi.stubGlobal('reportError', report);
    const broken = new Error('navigation');
    await submitWith(
      () => Promise.resolve(),
      'en',
      () => {
        throw broken;
      },
    );
    expect(screen.getByRole('alert')).toHaveTextContent('You may be signed in on this device.');
    expect(screen.queryByText(CREDENTIALS_TEXT)).toBeNull();
    expect(report).toHaveBeenCalledWith(broken);
    vi.unstubAllGlobals();
  });

  it('signs out only a session that opened after the form was removed', async () => {
    const signOut = vi.fn(async () => {});
    const onSuccess = vi.fn();
    await submitWith(async () => ({ signOut }), 'en', onSuccess);
    expect(onSuccess).toHaveBeenCalledTimes(1);
    expect(signOut).not.toHaveBeenCalled();

    let resolve!: (session: { signOut: () => Promise<void> }) => void;
    const { unmount } = await submitWith(() => new Promise((r) => (resolve = r)), 'en', onSuccess);
    unmount();
    await act(async () => resolve({ signOut }));
    expect(signOut).toHaveBeenCalledTimes(1);
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });
});

describe('Unconfirmed sign-in', () => {
  const WARNING = 'Sign-in could not be confirmed. You may be signed in on this device.';
  const json = (body: unknown, status = 200) =>
    new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
  const active = () => json({ state: 'active', locale: 'en', csrf_token: 'current' });
  const absent = () => json({ code: 'unauthenticated' }, 401);
  const server = vi.fn<typeof fetch>();
  const press = (name: string) => act(async () => void fireEvent.click(screen.getByRole('button', { name })));

  beforeEach(() => {
    server.mockReset();
    vi.stubGlobal('fetch', server);
  });
  afterEach(() => void vi.unstubAllGlobals());

  it('keeps the warning when a retry is refused', async () => {
    const authenticate = vi
      .fn<Authenticator>()
      .mockRejectedValueOnce(new SessionTransportError('unconfirmed'))
      .mockRejectedValueOnce(new SessionTransportError('credentials'));
    const { submit } = await submitWith(authenticate);
    await submit();
    expect(screen.getByText(WARNING)).toBeInTheDocument();
    expect(screen.getByText(CREDENTIALS_TEXT)).toBeInTheDocument();
  });

  it('is settled when the check finds no session', async () => {
    await submitWith(failing('unconfirmed'));
    server.mockResolvedValueOnce(absent());
    await press('Check my session');
    const settled = screen.getByText('You are not signed in on this device.');
    await waitFor(() => expect(settled).toHaveFocus());
    expect(screen.queryByText(WARNING)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Check my session' })).toBeNull();
  });

  it('keeps the warning when the check fails', async () => {
    await submitWith(failing('unconfirmed'));
    server.mockResolvedValueOnce(json({ code: 'unavailable' }, 503));
    await press('Check my session');
    expect(screen.getByText(WARNING)).toBeInTheDocument();
    expect(screen.getByText('Your session could not be checked.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Check my session' })).toBeInTheDocument();
  });

  it('can sign out a session it finds, and says so if that fails', async () => {
    await submitWith(failing('unconfirmed'));
    server.mockResolvedValueOnce(active());
    await press('Check my session');
    expect(screen.getByText('You are signed in on this device.')).toBeInTheDocument();

    server.mockResolvedValueOnce(json({ code: 'unavailable' }, 503));
    await press('Sign out');
    expect(screen.getByText(/You may still be signed in\./)).toBeInTheDocument();

    server.mockResolvedValueOnce(active()).mockResolvedValueOnce(new Response(null, { status: 204 }));
    await press('Sign out');
    expect(server.mock.lastCall?.[0]).toBe('/api/v1/session/logout');
    expect(screen.getByText('You are not signed in on this device.')).toBeInTheDocument();
  });

  it('can continue with a session it finds', async () => {
    const onSuccess = vi.fn();
    await submitWith(failing('unconfirmed'), 'en', onSuccess);
    server.mockResolvedValueOnce(active());
    await press('Check my session');
    await press('Continue');
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it('goes back to the warning when a later sign-in replaces the session it found', async () => {
    const authenticate = vi
      .fn<Authenticator>()
      .mockRejectedValueOnce(new SessionTransportError('unconfirmed'))
      .mockResolvedValueOnce({ verify: vi.fn() });
    const { submit } = await submitWith(authenticate);
    server.mockResolvedValueOnce(active());
    await press('Check my session');
    await submit();
    expect(screen.getByLabelText('Verification code')).toBeInTheDocument();
    expect(screen.queryByText('You are signed in on this device.')).toBeNull();
    expect(screen.getByText(WARNING)).toBeInTheDocument();
  });

  it('offers the check in Arabic', async () => {
    await submitWith(failing('unconfirmed'), 'ar');
    server.mockResolvedValueOnce(active());
    await press('تحقّق من جلستي');
    expect(screen.getByText('أنت مسجّل الدخول على هذا الجهاز.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'تسجيل الخروج' })).toBeInTheDocument();
  });

  it('survives a return from the verification step to the password form', async () => {
    await submitWith(async () => ({ verify: failing('unconfirmed') }));
    fireEvent.change(screen.getByLabelText('Verification code'), { target: { value: '123456' } });
    await press('Verify');
    await press('Start again');
    expect(screen.getByText(WARNING)).toBeInTheDocument();
  });
});

describe('Verification step', () => {
  const REFUSED = {
    en: /The code was not accepted, or this sign-in has expired\./,
    ar: /لم يُقبل الرمز، أو انتهت صلاحية محاولة الدخول هذه\./,
  };
  async function openStep(verify: PendingVerification['verify'], locale: Locale = 'en', onSuccess = vi.fn()) {
    await submitWith(async () => ({ verify }), locale, onSuccess);
    const code = screen.getByRole('textbox', { name: locale === 'en' ? 'Verification code' : 'رمز التحقق' });
    const send = async (value: string) => {
      fireEvent.change(code, { target: { value } });
      await act(async () => void fireEvent.submit(code.closest('form')!));
    };
    return { code, send, onSuccess };
  }

  it('replaces the password form, takes focus and says which methods work here', async () => {
    const { code } = await openStep(vi.fn());
    expect(code).toHaveFocus();
    expect(code).toHaveAttribute('inputmode', 'numeric');
    expect(code).toHaveAttribute('autocomplete', 'one-time-code');
    expect(code).toHaveAccessibleDescription(/Additional verification is required.*authenticator app/);
    expect(code).toHaveAccessibleDescription(/security key is not supported here/);
    expect(screen.queryByLabelText(/^Password/)).toBeNull();
    expect(screen.getByRole('heading', { level: 1, name: 'Enter your code' })).toBeInTheDocument();
    expect(document.title).toBe('QISHA — Enter your code');
  });

  it.each(['123-456', '\u2067123\u2011456\u2069', '\u200e123\u2013456\u200f'])(
    'accepts the pasted code %j',
    async (value) => {
      const verify = vi.fn(async () => {});
      const { send } = await openStep(verify);
      await send(value);
      expect(verify).toHaveBeenCalledWith('123456');
    },
  );

  it('completes sign-in only once the code is verified, accepting Arabic digits and spaces', async () => {
    const verify = vi.fn(async () => {});
    const { send, onSuccess } = await openStep(verify, 'ar');
    expect(onSuccess).not.toHaveBeenCalled();
    await send('١٢٣ ٤٥٦');
    expect(verify).toHaveBeenCalledWith('123456');
    expect(onSuccess).toHaveBeenCalledTimes(1);
  });

  it.each(['', 'abc'])('asks for digits before sending %j', async (value) => {
    const verify = vi.fn();
    const { code, send } = await openStep(verify);
    await send(value);
    expect(verify).not.toHaveBeenCalled();
    expect(code).toHaveAccessibleDescription(/Enter the digits shown in your authenticator app\./);
    expect(code).toHaveAttribute('aria-invalid', 'true');
    expect(code).toHaveFocus();
  });

  it.each(['en', 'ar'] as const)(
    'announces a refused code, clears it and keeps focus (%s)',
    async (locale) => {
      const { code, send, onSuccess } = await openStep(failing('credentials'), locale);
      await send('000000');
      expect(screen.getByRole('alert')).toHaveTextContent(REFUSED[locale]);
      expect(code).toHaveValue('');
      expect(code).toHaveFocus();
      expect(code).toHaveAttribute('aria-invalid', 'true');
      expect(code).toHaveAccessibleDescription(REFUSED[locale]);
      fireEvent.input(code, { target: { value: '1' } });
      expect(code).not.toHaveAttribute('aria-invalid');
      expect(onSuccess).not.toHaveBeenCalled();
    },
  );

  it('waits as long as the server asks, including before starting again', async () => {
    const verify = failing('rate_limited', 30);
    const { send } = await openStep(verify);
    await send('123456');
    expect(screen.getByRole('alert')).toHaveTextContent('Waiting time: 30 seconds.');
    await send('123456');
    expect(verify).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Start again' }));
    expect(screen.queryByLabelText(/^Password/)).toBeNull();
  });

  it('can start again from the password form', async () => {
    await openStep(vi.fn());
    fireEvent.click(screen.getByRole('button', { name: 'Start again' }));
    expect(screen.getByLabelText(/^Institutional identifier/)).toHaveFocus();
    expect(screen.getByLabelText(/^Password/)).toHaveValue('');
    expect(document.title).toBe('QISHA — Sign in');
  });
});

it('does not describe the connected sign-in page as a design preview', () => {
  render(
    <I18nextProvider i18n={createI18n('en')}>
      <LoginPage />
    </I18nextProvider>,
  );
  expect(screen.queryByText(/no real sign-in/i)).toBeNull();
  expect(screen.getByText('The figures on this page are synthetic sample data.')).toBeInTheDocument();
});
