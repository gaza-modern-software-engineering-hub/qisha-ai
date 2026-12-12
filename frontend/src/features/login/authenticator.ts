import type { Authenticator } from './types';

/**
 * Default for the product route: no authentication service is connected yet, so every
 * attempt fails closed. This never reports success for arbitrary credentials.
 */
export const unavailableAuthenticator: Authenticator = () =>
  Promise.reject(new Error('Authentication service is not connected.'));
