/** Same-origin M01 transport. Cookie and authorization decisions stay on the server. */
export type SessionReply = { state: 'active' | 'mfa_pending'; locale: 'ar' | 'en'; csrf_token: string };

export type SessionFailure =
  | 'credentials' // sign-in was refused; the server does not say why
  | 'unauthenticated' // there is no current session
  | 'rate_limited'
  | 'unavailable' // server or network failure
  | 'unexpected'; // any other refusal, or a reply outside the contract

export class SessionTransportError extends Error {
  readonly kind: SessionFailure;
  /** Delay the server asked for before another attempt, when it gave one. */
  readonly retryAfterSeconds?: number;

  constructor(kind: SessionFailure = 'unexpected', retryAfterSeconds?: number) {
    super('Session request failed.');
    this.kind = kind;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

function failure(response: Response): SessionTransportError {
  const header = response.headers.get('retry-after')?.trim() ?? '';
  const seconds = /^\d+$/.test(header) && Number(header) > 0 ? Number(header) : undefined;
  if (response.status === 429) return new SessionTransportError('rate_limited', seconds);
  if (response.status >= 500) return new SessionTransportError('unavailable', seconds);
  return new SessionTransportError(response.status === 401 ? 'unauthenticated' : 'unexpected');
}

const isUnauthenticated = (error: unknown) =>
  error instanceof SessionTransportError && error.kind === 'unauthenticated';

/** The server localizes JSON replies from this header, so it follows the interface, not the browser. */
const jsonHeaders = () => ({
  Accept: 'application/json',
  'Accept-Language': document.documentElement.lang || 'en',
});

export function createSessionTransport(request: typeof fetch = fetch) {
  async function send(path: string, options: RequestInit = {}): Promise<Response> {
    try {
      return await request(path, {
        ...options,
        credentials: 'same-origin',
        mode: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
      });
    } catch {
      throw new SessionTransportError('unavailable');
    }
  }
  async function read(response: Response): Promise<Record<string, unknown>> {
    if (!response.ok) throw failure(response);
    if (!response.headers.get('content-type')?.startsWith('application/json')) {
      throw new SessionTransportError();
    }
    const body: unknown = await response.json().catch(() => null);
    if (!body || typeof body !== 'object' || Array.isArray(body)) throw new SessionTransportError();
    return body as Record<string, unknown>;
  }
  async function json(path: string): Promise<Record<string, unknown>> {
    return read(await send(path, { headers: jsonHeaders() }));
  }
  function token(body: Record<string, unknown>): string {
    if (typeof body.csrf_token !== 'string' || !body.csrf_token || body.csrf_token.length > 256) {
      throw new SessionTransportError();
    }
    return body.csrf_token;
  }
  return {
    /** False means the server reported no active session. Rejects when that cannot be established. */
    async hasCurrentSession(): Promise<boolean> {
      try {
        const { state } = await json('/api/v1/session');
        if (state !== 'active' && state !== 'mfa_pending') throw new SessionTransportError();
        return state === 'active';
      } catch (error) {
        if (isUnauthenticated(error)) return false;
        throw error;
      }
    },
    /** Resolves once no current session remains, including one that had already ended. */
    async signOut(): Promise<void> {
      try {
        const current = await json('/api/v1/session');
        if (current.state !== 'active') throw new SessionTransportError();
        const response = await send('/api/v1/session/logout', {
          method: 'POST',
          headers: { 'X-CSRF-Token': token(current) },
        });
        if (response.status !== 204) throw failure(response);
      } catch (error) {
        if (!isUnauthenticated(error)) throw error;
      }
    },
    async signIn(identifier: string, password: string): Promise<SessionReply> {
      const csrf = token(await json('/api/v1/session/csrf'));
      const response = await send('/api/v1/session', {
        method: 'POST',
        headers: { ...jsonHeaders(), 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ login_handle: identifier, password }),
      });
      // One uniform outcome for every refusal of the submitted details.
      if (response.status === 400 || response.status === 401) throw new SessionTransportError('credentials');
      const body = await read(response);
      if (
        (body.state !== 'active' && body.state !== 'mfa_pending') ||
        (body.locale !== 'ar' && body.locale !== 'en')
      )
        throw new SessionTransportError();
      token(body);
      if (body.state === 'mfa_pending')
        return { state: body.state, locale: body.locale, csrf_token: token(body) };
      const current = await json('/api/v1/session');
      if (current.state !== 'active' || (current.locale !== 'ar' && current.locale !== 'en'))
        throw new SessionTransportError();
      return { state: 'active', locale: current.locale, csrf_token: token(current) };
    },
  };
}
