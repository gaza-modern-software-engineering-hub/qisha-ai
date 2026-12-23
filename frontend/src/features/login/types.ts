export interface Credentials {
  identifier: string;
  password: string;
}

/** Login completes only with an active server session; MFA remains explicit. */
export type Authenticator = (credentials: Credentials) => Promise<void | 'mfa_pending'>;

export type LoginStatus = 'idle' | 'submitting' | 'failed' | 'succeeded' | 'mfa_pending';
