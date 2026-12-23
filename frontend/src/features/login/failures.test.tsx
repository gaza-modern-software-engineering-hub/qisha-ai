import { act, fireEvent, render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createI18n, type Locale } from '../../i18n/i18n';
import LoginPage from './LoginPage';
import { SessionTransportError, type SessionFailure } from './sessionTransport';
import type { Authenticator } from './types';

const CREDENTIALS_TEXT = /Check your details|تحقّق من بياناتك/;

async function submitWith(authenticate: Authenticator, locale: Locale = 'en') {
  const { container } = render(
    <I18nextProvider i18n={createI18n(locale)}>
      <LoginPage authenticate={authenticate} />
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
  vi.fn<Authenticator>(() => Promise.reject(new SessionTransportError(kind, seconds)));

beforeEach(() => window.localStorage.clear());

describe('Login failure messages', () => {
  it.each([
    ['rate_limited', 'en', 'Too many sign-in attempts. Wait before you try again.'],
    ['rate_limited', 'ar', 'محاولات كثيرة لتسجيل الدخول. انتظر قبل المحاولة مرة أخرى.'],
    ['unavailable', 'en', 'The sign-in service is unavailable. This does not mean your details are wrong.'],
    ['unavailable', 'ar', 'خدمة تسجيل الدخول غير متاحة. هذا لا يعني أن بياناتك خاطئة.'],
    ['unexpected', 'en', 'Sign-in could not be completed. Try again.'],
    ['unauthenticated', 'ar', 'لم يكتمل تسجيل الدخول. حاول مرة أخرى.'],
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
    expect(screen.getByRole('alert')).toHaveTextContent('Waiting time: 30 seconds.');
    expect(button).toHaveAttribute('aria-disabled', 'true');

    await act(() => vi.advanceTimersByTimeAsync(29_000));
    await submit();
    expect(authenticate).toHaveBeenCalledTimes(1);

    await act(() => vi.advanceTimersByTimeAsync(1_000));
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByText('You can try to sign in again now.')).toBeInTheDocument();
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

describe('Pending verification', () => {
  it.each([
    ['en', 'This app does not support the verification step yet, so you cannot finish signing in here.'],
    ['ar', 'لا يدعم هذا التطبيق خطوة التحقق بعد، لذلك لا يمكنك إكمال تسجيل الدخول هنا.'],
  ] as const)('says that the step cannot be completed here (%s)', async (locale, text) => {
    await submitWith(async () => 'mfa_pending', locale);
    expect(screen.getByText(text)).toBeInTheDocument();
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
