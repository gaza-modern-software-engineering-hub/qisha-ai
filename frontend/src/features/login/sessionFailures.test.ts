import { createSessionTransport } from './sessionTransport';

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
