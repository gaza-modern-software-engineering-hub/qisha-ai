/** Same-origin M01 transport. Cookie and authorization decisions stay on the server. */
export type SessionReply = { state: 'active' | 'mfa_pending'; locale: 'ar' | 'en'; csrf_token: string };
export class SessionTransportError extends Error {
  constructor() {
    super('Session request failed.');
  }
}

export function createSessionTransport(request: typeof fetch = fetch) {
  async function json(path: string, options: RequestInit = {}): Promise<Record<string, unknown>> {
    const response = await request(path, {
      ...options,
      credentials: 'same-origin',
      mode: 'same-origin',
      cache: 'no-store',
      redirect: 'error',
      headers: { Accept: 'application/json', ...options.headers },
    });
    if (!response.ok || !response.headers.get('content-type')?.startsWith('application/json')) {
      throw new SessionTransportError();
    }
    const body: unknown = await response.json();
    if (!body || typeof body !== 'object' || Array.isArray(body)) throw new SessionTransportError();
    return body as Record<string, unknown>;
  }
  function token(body: Record<string, unknown>): string {
    if (typeof body.csrf_token !== 'string' || !body.csrf_token || body.csrf_token.length > 256) {
      throw new SessionTransportError();
    }
    return body.csrf_token;
  }
  return {
    async signOut(): Promise<void> {
      const current = await json('/api/v1/session');
      if (current.state !== 'active') throw new SessionTransportError();
      const csrf = token(current);
      const response = await request('/api/v1/session/logout', {
        method: 'POST',
        credentials: 'same-origin',
        mode: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        headers: { 'X-CSRF-Token': csrf },
      });
      if (response.status !== 204) throw new SessionTransportError();
    },
    async signIn(identifier: string, password: string): Promise<SessionReply> {
      const csrf = token(await json('/api/v1/session/csrf'));
      const body = await json('/api/v1/session', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify({ login_handle: identifier, password }),
      });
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
