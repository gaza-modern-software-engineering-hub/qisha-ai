import { createSessionTransport, SESSION_TIMEOUT_MS } from './sessionTransport';

const problem = (status: number, code: string, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify({ type: 'about:blank', title: code, status, code, request_id: 'r' }), {
    status,
    headers: { 'content-type': 'application/problem+json', ...headers },
  });
const reply = (body: unknown) =>
  new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
const requestOf = (...responses: (Response | Error)[]) => {
  const request = vi.fn<typeof fetch>();
  for (const r of responses) {
    if (r instanceof Error) request.mockRejectedValueOnce(r);
    else request.mockResolvedValueOnce(r);
  }
  return request;
};
const csrf = () => reply({ csrf_token: 'pre' });
const signIn = (request: typeof fetch) => createSessionTransport(request).signIn('staff-1', 'private');

describe('sign-in failures', () => {
  it.each([
    ['wrong credentials', [csrf(), problem(401, 'invalid_credentials')], { kind: 'credentials' }],
    ['a handle the contract does not accept', [csrf(), problem(400, 'bad_request')], { kind: 'credentials' }],
    [
      'a rate limit before credentials are sent',
      [problem(429, 'rate_limited', { 'Retry-After': '30' })],
      { kind: 'rate_limited', retryAfterSeconds: 30 },
    ],
    [
      'a rate limit on sign-in',
      [csrf(), problem(429, 'rate_limited', { 'Retry-After': '7' })],
      { kind: 'rate_limited', retryAfterSeconds: 7 },
    ],
    [
      'a rate limit without a usable delay',
      [problem(429, 'rate_limited', { 'Retry-After': 'soon' })],
      { kind: 'rate_limited', retryAfterSeconds: undefined },
    ],
    ['an unavailable service', [csrf(), problem(503, 'unavailable')], { kind: 'unavailable' }],
    ['an internal error', [csrf(), problem(500, 'internal_error')], { kind: 'unavailable' }],
    ['a network failure', [new TypeError('Failed to fetch')], { kind: 'unavailable' }],
    ['a rejected CSRF token', [csrf(), problem(403, 'csrf_rejected')], { kind: 'unexpected' }],
    [
      'a session that is not current after sign-in',
      [csrf(), reply({ state: 'active', locale: 'en', csrf_token: 's' }), problem(401, 'unauthenticated')],
      { kind: 'unauthenticated' },
    ],
    [
      'a body that is not JSON',
      [new Response('<', { status: 200, headers: { 'content-type': 'application/json' } })],
      { kind: 'unexpected' },
    ],
  ])('reports %s', async (_name, responses, expected) => {
    await expect(signIn(requestOf(...responses))).rejects.toMatchObject(expected);
  });
});

describe('a session opened but not confirmed', () => {
  const opened = () => reply({ state: 'active', locale: 'en', csrf_token: 'opened' });
  const ended = () => new Response(null, { status: 204 });

  it.each([
    ['cannot be read', () => problem(503, 'unavailable'), 'unavailable'],
    ['has no CSRF token', () => reply({ state: 'active', locale: 'en' }), 'unexpected'],
  ])('is signed out with its own token when it %s', async (_name, confirmation, kind) => {
    const request = requestOf(csrf(), opened(), confirmation(), ended());
    await expect(signIn(request)).rejects.toMatchObject({ kind });
    expect(request.mock.lastCall).toEqual([
      '/api/v1/session/logout',
      expect.objectContaining({ method: 'POST', headers: { 'X-CSRF-Token': 'opened' } }),
    ]);
  });

  it.each([problem(503, 'unavailable'), new TypeError('Failed to fetch')])(
    'is reported as possibly open when the sign-out fails too',
    async (signOutReply) => {
      const request = requestOf(csrf(), opened(), problem(503, 'unavailable'), signOutReply);
      await expect(signIn(request)).rejects.toMatchObject({ kind: 'unconfirmed' });
    },
  );

  it('is unconfirmed when the server reports a different session, which is left alone', async () => {
    const other = reply({ state: 'active', locale: 'en', csrf_token: 'other' });
    const request = requestOf(csrf(), opened(), other);
    await expect(signIn(request)).rejects.toMatchObject({ kind: 'unconfirmed' });
    expect(request).toHaveBeenCalledTimes(3); // no logout
  });

  it('is reported as possibly open when the reply has no token to sign out with', async () => {
    const request = requestOf(csrf(), reply({ state: 'active', locale: 'en' }));
    await expect(signIn(request)).rejects.toMatchObject({ kind: 'unconfirmed' });
  });
});

describe('time limit', () => {
  beforeEach(() => void vi.useFakeTimers());
  afterEach(() => void vi.useRealTimers());
  const never = () => new Promise<never>(() => {});
  const stalledBody = () =>
    new Response(new ReadableStream(), { status: 200, headers: { 'content-type': 'application/json' } });

  it.each([
    ['never answers', never],
    ['stops while sending the body', async () => stalledBody()],
  ])('ends a session check whose server %s', async (_name, answer) => {
    const request = vi.fn<typeof fetch>(answer);
    const check = expect(createSessionTransport(request).hasCurrentSession()).rejects.toMatchObject({
      kind: 'unavailable',
    });
    await vi.advanceTimersByTimeAsync(SESSION_TIMEOUT_MS);
    await check;
    expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
  });

  it('says that a sign-in without an answer may have been accepted', async () => {
    const request = vi.fn<typeof fetch>(never).mockResolvedValueOnce(csrf());
    const attempt = expect(signIn(request)).rejects.toMatchObject({ kind: 'unconfirmed' });
    await vi.advanceTimersByTimeAsync(SESSION_TIMEOUT_MS);
    await attempt;
  });

  it('treats a connection lost after sending the details the same way', async () => {
    const request = requestOf(csrf(), new TypeError('Failed to fetch'));
    await expect(signIn(request)).rejects.toMatchObject({ kind: 'unconfirmed' });
  });
});

describe('authenticator-app verification', () => {
  const verify = (request: typeof fetch) => createSessionTransport(request).verifyTotp('123456', 'pending');
  const active = () => reply({ state: 'active', locale: 'en', csrf_token: 'rotated' });

  it('sends the code with the pending token and confirms the session', async () => {
    const request = requestOf(active(), active());
    await verify(request);
    expect(request.mock.calls[0]).toEqual([
      '/api/v1/session/mfa',
      expect.objectContaining({
        method: 'POST',
        headers: expect.objectContaining({ 'X-CSRF-Token': 'pending' }),
        body: JSON.stringify({ factor_type: 'totp', assertion: '123456' }),
      }),
    ]);
    expect(request.mock.calls[1][0]).toBe('/api/v1/session');
  });

  it.each([
    ['a refused code', problem(401, 'unauthenticated'), { kind: 'credentials' }],
    [
      'a rate limit',
      problem(429, 'rate_limited', { 'Retry-After': '9' }),
      { kind: 'rate_limited', retryAfterSeconds: 9 },
    ],
  ])('reports %s', async (_name, response, expected) => {
    await expect(verify(requestOf(response))).rejects.toMatchObject(expected);
  });

  it('does not accept a session that is still pending', async () => {
    const pending = reply({ state: 'mfa_pending', locale: 'en', csrf_token: 'x' });
    await expect(verify(requestOf(pending, problem(401, 'unauthenticated')))).rejects.toThrow();
  });
});

describe('request language', () => {
  it('asks the server for the language shown in the interface', async () => {
    document.documentElement.lang = 'ar';
    const request = requestOf(problem(503, 'unavailable'));
    await signIn(request).catch(() => {});
    expect(request.mock.calls[0][1]?.headers).toMatchObject({ 'Accept-Language': 'ar' });
    document.documentElement.lang = 'en';
  });
});

describe('current session', () => {
  const current = (r: Response | Error) => createSessionTransport(requestOf(r)).hasCurrentSession();

  it('is present only when the server reports an active session', async () => {
    expect(await current(reply({ state: 'active' }))).toBe(true);
    expect(await current(reply({ state: 'mfa_pending' }))).toBe(false);
    expect(await current(problem(401, 'unauthenticated'))).toBe(false);
  });

  it.each([
    problem(503, 'unavailable'),
    new TypeError('Failed to fetch'),
    reply({ state: 'authenticated' }),
    new Response('<html>', { status: 200, headers: { 'content-type': 'text/html' } }),
  ])('is unknown, not absent, when it cannot be read', async (r) => {
    await expect(current(r)).rejects.toThrow();
  });
});

describe('sign-out', () => {
  it('succeeds when the session has already ended', async () => {
    const before = requestOf(problem(401, 'unauthenticated'));
    await createSessionTransport(before).signOut();
    expect(before).toHaveBeenCalledTimes(1);

    const during = requestOf(
      reply({ state: 'active', csrf_token: 'current' }),
      problem(401, 'unauthenticated'),
    );
    await createSessionTransport(during).signOut();
  });

  it('fails when the server did not confirm it', async () => {
    const request = requestOf(reply({ state: 'active', csrf_token: 'current' }), problem(503, 'unavailable'));
    await expect(createSessionTransport(request).signOut()).rejects.toMatchObject({ kind: 'unavailable' });
  });
});
