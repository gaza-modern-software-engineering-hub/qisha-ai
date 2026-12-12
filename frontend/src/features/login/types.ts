export interface Credentials {
  identifier: string;
  password: string;
}

/**
 * Contract-free seam for a future authentication service.
 * Resolving means "authenticated"; rejecting means "failed". No API shape, token or
 * session format is assumed here (W05 requirements are not confirmed).
 */
export type Authenticator = (credentials: Credentials) => Promise<void>;

export type LoginStatus = 'idle' | 'submitting' | 'failed' | 'succeeded';
