import type { Authenticator } from './types';
import { createSessionTransport } from './sessionTransport';

/** Only a verified current server session completes sign-in. */
export const canonicalAuthenticator: Authenticator = async ({ identifier, password }) => {
  const result = await createSessionTransport().signIn(identifier, password);
  if (result.state === 'mfa_pending') return 'mfa_pending';
};

/** Kept for explicit disconnected previews and existing integration seams. */
export const unavailableAuthenticator: Authenticator = () =>
  Promise.reject(new Error('Authentication service is not connected.'));
