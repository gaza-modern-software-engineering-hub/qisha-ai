export interface Credentials {
  identifier: string;
  password: string;
}

/** A sign-in the server holds until a second factor is verified. */
export interface PendingVerification {
  /** Resolves only once the server session is active. */
  verify: (code: string) => Promise<void>;
}

/**
 * Login completes only with an active server session; MFA remains explicit.
 * A bare 'mfa_pending' reports the state without offering a way to complete it.
 */
export type Authenticator = (credentials: Credentials) => Promise<void | 'mfa_pending' | PendingVerification>;
