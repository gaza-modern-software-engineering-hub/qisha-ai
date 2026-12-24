import type { Authenticator } from './types';
import { createSessionTransport } from './sessionTransport';

/** Only a verified current server session completes sign-in. */
export const canonicalAuthenticator: Authenticator = async ({ identifier, password }) => {
  const transport = createSessionTransport();
  const result = await transport.signIn(identifier, password);
  // The pending token lives only in this closure, never in storage.
  if (result.state === 'mfa_pending') {
    return { verify: (code) => transport.verifyTotp(code, result.csrf_token) };
  }
};

/** Kept for explicit disconnected previews and existing integration seams. */
export const unavailableAuthenticator: Authenticator = () =>
  Promise.reject(new Error('Authentication service is not connected.'));
