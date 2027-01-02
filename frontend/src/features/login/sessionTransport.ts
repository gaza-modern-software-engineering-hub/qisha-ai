/** Same-origin M01 transport. Cookie and authorization decisions stay on the server. */
export type SessionReply = { state: 'active' | 'mfa_pending'; locale: 'ar' | 'en'; csrf_token: string };

export type SessionFailure =
  | 'credentials' // sign-in was refused; the server does not say why
  | 'unauthenticated' // there is no current session
  | 'rate_limited'
  | 'unavailable' // server or network failure
  | 'unconfirmed' // sign-in may have opened a session that could not be verified or ended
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

function failure(response: Pick<Response, 'status' | 'headers'>): SessionTransportError {
  const header = response.headers.get('retry-after')?.trim() ?? '';
  const seconds = /^\d+$/.test(header) && Number(header) > 0 ? Number(header) : undefined;
  if (response.status === 429) return new SessionTransportError('rate_limited', seconds);
  if (response.status >= 500) return new SessionTransportError('unavailable', seconds);
  return new SessionTransportError(response.status === 401 ? 'unauthenticated' : 'unexpected');
}

const isUnauthenticated = (error: unknown) =>
  error instanceof SessionTransportError && error.kind === 'unauthenticated';

const isUnconfirmed = (error: unknown) =>
  error instanceof SessionTransportError && error.kind === 'unconfirmed';

/** The server localizes JSON replies from this header, so it follows the interface, not the browser. */
const jsonHeaders = () => ({
  Accept: 'application/json',
  'Accept-Language': document.documentElement.lang || 'en',
});

/** Longest wait for one complete reply, including its body. */
export const SESSION_TIMEOUT_MS = 15_000;

interface Reply {
  ok: boolean;
  status: number;
  headers: Headers;
  text: string;
}

function parse(reply: Reply): Record<string, unknown> {
  if (!reply.ok) throw failure(reply);
  if (!reply.headers.get('content-type')?.startsWith('application/json')) throw new SessionTransportError();
  let body: unknown;
  try {
    body = JSON.parse(reply.text);
  } catch {
    throw new SessionTransportError();
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) throw new SessionTransportError();
  return body as Record<string, unknown>;
}

function token(body: Record<string, unknown>): string {
  if (typeof body.csrf_token !== 'string' || !body.csrf_token || body.csrf_token.length > 256) {
    throw new SessionTransportError();
  }
  return body.csrf_token;
}

function locale(body: Record<string, unknown>): 'ar' | 'en' {
  if (body.locale !== 'ar' && body.locale !== 'en') throw new SessionTransportError();
  return body.locale;
}

export function createSessionTransport(request: typeof fetch = fetch) {
  /** Rejects as `unavailable` when no complete reply arrives in time. */
  async function send(path: string, options: RequestInit): Promise<Reply> {
    const abort = new AbortController();
    let timer: number | undefined;
    const expired = new Promise<never>((_, reject) => {
      timer = window.setTimeout(() => {
        abort.abort();
        reject(new Error('Session request timed out.'));
      }, SESSION_TIMEOUT_MS);
    });
    const answered = async (): Promise<Reply> => {
      const response = await request(path, {
        ...options,
        credentials: 'same-origin',
        mode: 'same-origin',
        cache: 'no-store',
        redirect: 'error',
        signal: abort.signal,
      });
      const { ok, status, headers } = response;
      return { ok, status, headers, text: await response.text() };
    };
    try {
      return await Promise.race([answered(), expired]);
    } catch {
      throw new SessionTransportError('unavailable');
    } finally {
      window.clearTimeout(timer);
    }
  }
  const readSession = async () => parse(await send('/api/v1/session', { headers: jsonHeaders() }));
  const revoke = (csrf: string) =>
    send('/api/v1/session/logout', { method: 'POST', headers: { 'X-CSRF-Token': csrf } });

  /** Ends the session that `csrf` belongs to. The server refuses the token for any other session. */
  async function endSession(csrf: string): Promise<void> {
    const reply = await revoke(csrf);
    if (reply.status !== 204 && reply.status !== 401) throw failure(reply);
  }

  /** Ends a session this page opened but cannot use; returns the failure to report. */
  async function abandon(csrf: string | undefined, cause: unknown): Promise<unknown> {
    if (isUnauthenticated(cause)) return cause; // the server already reports no session
    if (csrf === undefined || isUnconfirmed(cause)) return new SessionTransportError('unconfirmed');
    return endSession(csrf).then(
      () => cause,
      () => new SessionTransportError('unconfirmed'),
    );
  }

  /** Submits sign-in details and accepts the resulting session only once the server confirms it. */
  async function authenticate(path: string, csrf: string, details: object): Promise<SessionReply> {
    let reply: Reply;
    try {
      reply = await send(path, {
        method: 'POST',
        headers: { ...jsonHeaders(), 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
        body: JSON.stringify(details),
      });
    } catch {
      throw new SessionTransportError('unconfirmed'); // the server may have accepted the details
    }
    // One uniform outcome for every refusal of the submitted details.
    if (reply.status === 400 || reply.status === 401) throw new SessionTransportError('credentials');
    if (!reply.ok) throw failure(reply);
    let opened: string | undefined;
    try {
      const body = parse(reply);
      opened = token(body);
      if (body.state === 'mfa_pending') {
        return { state: 'mfa_pending', locale: locale(body), csrf_token: opened };
      }
      if (body.state !== 'active') throw new SessionTransportError();
      locale(body);
      const current = await readSession();
      if (current.state !== 'active') throw new SessionTransportError();
      // Another session, for example from another tab: not this sign-in, and not ours to end.
      if (token(current) !== opened) throw new SessionTransportError('unconfirmed');
      return { state: 'active', locale: locale(current), csrf_token: opened };
    } catch (error) {
      throw await abandon(opened, error);
    }
  }

  return {
    endSession,
    /** False means the server reported no active session. Rejects when that cannot be established. */
    async hasCurrentSession(): Promise<boolean> {
      try {
        const { state } = await readSession();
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
        const current = await readSession();
        if (current.state !== 'active') throw new SessionTransportError();
        const reply = await revoke(token(current));
        if (reply.status !== 204) throw failure(reply);
      } catch (error) {
        if (!isUnauthenticated(error)) throw error;
      }
    },
    async signIn(identifier: string, password: string): Promise<SessionReply> {
      const csrf = token(parse(await send('/api/v1/session/csrf', { headers: jsonHeaders() })));
      return authenticate('/api/v1/session', csrf, { login_handle: identifier, password });
    },
    /** Completes a pending sign-in with an authenticator-app code; resolves to the new session's token. */
    async verifyTotp(code: string, csrf: string): Promise<string> {
      const { state, csrf_token } = await authenticate('/api/v1/session/mfa', csrf, {
        factor_type: 'totp',
        assertion: code,
      });
      if (state !== 'active') throw new SessionTransportError();
      return csrf_token;
    },
  };
}
