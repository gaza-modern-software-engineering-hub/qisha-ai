import type { Authenticator, OpenedSession } from './types';
import { createSessionTransport } from './sessionTransport';

/** Only a verified current server session completes sign-in. */
export const canonicalAuthenticator: Authenticator = async ({ identifier, password }) => {
  const transport = createSessionTransport();
  const opened = (csrf: string): OpenedSession => ({ signOut: () => transport.endSession(csrf) });
  const result = await transport.signIn(identifier, password);
  // The pending token lives only in this closure, never in storage.
  if (result.state === 'mfa_pending') {
    return { verify: async (code) => opened(await transport.verifyTotp(code, result.csrf_token)) };
  }
  return opened(result.csrf_token);
};

/** Kept for explicit disconnected previews and existing integration seams. */
export const unavailableAuthenticator: Authenticator = () =>
  Promise.reject(new Error('Authentication service is not connected.'));
