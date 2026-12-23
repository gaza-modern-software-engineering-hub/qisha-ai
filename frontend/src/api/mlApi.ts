/**
 * Typed access to ML-derived information THROUGH THE BACKEND ONLY: the browser never talks to the ML service. The paths below
 * are the frontend's PROPOSED contract; the backend has no such routes yet, so with the default configuration (no base URL)
 * every call resolves to `disabled` and nothing is requested. No value is ever fabricated: on any failure the caller gets a
 * typed non-ready state. Not yet used by any screen.
 */

export type ApiState = 'disabled' | 'unauthorized' | 'forbidden' | 'unavailable' | 'error';

export type ApiResult<T> = { status: 'ready'; data: T } | { status: ApiState; code?: string; retryable?: boolean };

export interface ApiConfig {
  /** Empty or undefined means the integration is off (default). */
  baseUrl?: string;
  /** Supplies the session bearer token held by the app's auth layer. Never read from or written to web storage here. */
  getToken?: () => string | null | undefined;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
}

export interface ModelAvailability {
  state: string;
  reasons: string[];
  modelVersion: string | null;
}

const SEGMENT = /^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$/;

export function configFromEnv(env: Record<string, string | undefined> = import.meta.env as Record<string, string | undefined>): ApiConfig {
  return { baseUrl: env.VITE_QISHA_API_BASE_URL?.trim() || undefined };
}

export function createMlApi(config: ApiConfig) {
  const doFetch = config.fetchImpl ?? ((...a: Parameters<typeof fetch>) => fetch(...a));

  async function get<T>(path: string, map: (raw: unknown) => T | null): Promise<ApiResult<T>> {
    if (!config.baseUrl) return { status: 'disabled' };
    const token = config.getToken?.();
    if (!token) return { status: 'unauthorized', code: 'no_session' };
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), config.timeoutMs ?? 10_000);
    try {
      const res = await doFetch(config.baseUrl.replace(/\/+$/, '') + path, {
        method: 'GET',
        headers: { Accept: 'application/json', Authorization: `Bearer ${token}` },
        credentials: 'omit',
        signal: ctl.signal,
      });
      if (res.status === 401) return { status: 'unauthorized' };
      if (res.status === 403) return { status: 'forbidden' };
      if (res.status === 404 || res.status === 501) return { status: 'unavailable', code: 'not_provided' };
      if (!res.ok) return { status: res.status >= 500 ? 'unavailable' : 'error', retryable: res.status >= 500 };
      const data = map(await res.json().catch(() => null));
      return data === null ? { status: 'error', code: 'bad_response' } : { status: 'ready', data };
    } catch {
      return { status: 'unavailable', code: 'unreachable', retryable: true };
    } finally {
      clearTimeout(timer);
    }
  }

  return {
    /** Whether a model exists for an objective. `MODEL_UNAVAILABLE` is a normal answer and must be shown as such. */
    modelAvailability(objective: string): Promise<ApiResult<ModelAvailability>> {
      if (!SEGMENT.test(objective)) return Promise.resolve({ status: 'error', code: 'bad_objective' });
      return get(`/ml/objectives/${objective}/model-availability`, (raw) => {
        const r = raw as { state?: unknown; reasons?: unknown; model_version?: unknown } | null;
        if (!r || typeof r.state !== 'string') return null;
        return {
          state: r.state,
          reasons: Array.isArray(r.reasons) ? r.reasons.filter((x): x is string => typeof x === 'string') : [],
          modelVersion: typeof r.model_version === 'string' ? r.model_version : null,
        };
      });
    },
  };
}

/** True only when the backend explicitly says a real model is eligible; every other state, including errors, is "no model". */
export const hasUsableModel = (r: ApiResult<ModelAvailability>): boolean => r.status === 'ready' && r.data.state === 'MODEL_ELIGIBLE';
