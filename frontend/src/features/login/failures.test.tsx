import { act, fireEvent, render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createI18n, type Locale } from '../../i18n/i18n';
import LoginPage from './LoginPage';
import { SessionTransportError, type SessionFailure } from './sessionTransport';
import type { Authenticator, PendingVerification } from './types';

const CREDENTIALS_TEXT = /Check your details|تحقّق من بياناتك/;

async function submitWith(authenticate: Authenticator, locale: Locale = 'en', onSuccess?: () => void) {
  const { container } = render(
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
  return { submit, button: container.querySelector('button[type=submit]')! };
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
  });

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
