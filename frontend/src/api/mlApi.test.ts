import { describe, expect, it, vi } from 'vitest';
import { createMlApi, hasUsableModel } from './mlApi';

const json = (status: number, body: unknown) => Promise.resolve(new Response(JSON.stringify(body), { status }));
const make = (impl: typeof fetch, token: string | null = 't') =>
  createMlApi({ baseUrl: 'http://127.0.0.1:9/api/', getToken: () => token, fetchImpl: impl });

describe('mlApi', () => {
  it('does nothing when no base URL is configured', async () => {
    const f = vi.fn();
    const r = await createMlApi({ getToken: () => 't', fetchImpl: f as unknown as typeof fetch }).modelAvailability('WITHDRAWAL_RISK');
    expect(r).toEqual({ status: 'disabled' });
    expect(f).not.toHaveBeenCalled();
  });
  it('does not call without a session token', async () => {
    const f = vi.fn();
    expect((await make(f as unknown as typeof fetch, null).modelAvailability('X1')).status).toBe('unauthorized');
    expect(f).not.toHaveBeenCalled();
  });
  it('sends a bearer token, no cookies, and maps the response', async () => {
    const f = vi.fn(() => json(200, { state: 'MODEL_UNAVAILABLE', reasons: ['a', 3], model_version: null }));
    const r = await make(f as unknown as typeof fetch).modelAvailability('WITHDRAWAL_RISK');
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('http://127.0.0.1:9/api/ml/objectives/WITHDRAWAL_RISK/model-availability');
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer t');
    expect(init.credentials).toBe('omit');
    expect(r).toEqual({ status: 'ready', data: { state: 'MODEL_UNAVAILABLE', reasons: ['a'], modelVersion: null } });
    expect(hasUsableModel(r)).toBe(false);
  });
  it.each([
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [404, 'unavailable'],
    [503, 'unavailable'],
    [422, 'error'],
  ])('maps HTTP %i to %s', async (code, status) => {
    expect((await make((() => json(code, {})) as unknown as typeof fetch).modelAvailability('X1')).status).toBe(status);
  });
  it('treats a malformed body and a network failure as non-ready', async () => {
    expect((await make((() => json(200, { nope: 1 })) as unknown as typeof fetch).modelAvailability('X1')).status).toBe('error');
    const down = (() => Promise.reject(new Error('x'))) as unknown as typeof fetch;
    expect(await make(down).modelAvailability('X1')).toMatchObject({ status: 'unavailable', retryable: true });
  });
  it('refuses unsafe path segments before any call', async () => {
    const f = vi.fn();
    expect((await make(f as unknown as typeof fetch).modelAvailability('../x')).status).toBe('error');
    expect(f).not.toHaveBeenCalled();
  });
  it('only MODEL_ELIGIBLE counts as a usable model', () => {
    expect(hasUsableModel({ status: 'ready', data: { state: 'MODEL_ELIGIBLE', reasons: [], modelVersion: 'v1' } })).toBe(true);
    expect(hasUsableModel({ status: 'unavailable' })).toBe(false);
  });
});
