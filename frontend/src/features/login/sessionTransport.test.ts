import { describe, expect, it, vi } from 'vitest';
import { createSessionTransport } from './sessionTransport';
const reply = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' },
  });

describe('canonical M01 login transport', () => {
  it.each(['active', 'mfa_pending'] as const)(
    'preserves server %s state and cookie CSRF flow',
    async (state) => {
      const request = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(reply({ csrf_token: 'pre-token' }))
        .mockResolvedValueOnce(reply({ state, locale: 'ar', csrf_token: 'session-token' }))
        .mockResolvedValueOnce(reply({ state: 'active', locale: 'ar', csrf_token: 'session-token' }));
      expect(await createSessionTransport(request).signIn('staff-1', 'private')).toEqual({
        state,
        locale: 'ar',
        csrf_token: 'session-token',
      });
      expect(request.mock.calls[1]).toEqual([
        '/api/v1/session',
        expect.objectContaining({
          credentials: 'same-origin',
          mode: 'same-origin',
          cache: 'no-store',
          redirect: 'error',
          headers: expect.objectContaining({ 'X-CSRF-Token': 'pre-token' }),
          body: JSON.stringify({ login_handle: 'staff-1', password: 'private' }),
        }),
      ]);
    },
  );
  it('does not send credentials if the pre-session response is invalid', async () => {
    const request = vi.fn<typeof fetch>().mockResolvedValue(reply({ csrf_token: '' }));
    await expect(createSessionTransport(request).signIn('staff-1', 'private')).rejects.toThrow();
    expect(request).toHaveBeenCalledTimes(1);
  });
  it.each([reply({}, 401), reply({ state: 'authenticated', locale: 'en', csrf_token: 'x' })])(
    'rejects unsuccessful or invented session states',
    async (result) => {
      const request = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(reply({ csrf_token: 'pre' }))
        .mockResolvedValueOnce(result);
      await expect(createSessionTransport(request).signIn('staff-1', 'private')).rejects.toThrow();
    },
  );
});

it('logs out only using a current cookie-session CSRF token', async () => {
  const request = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(reply({ state: 'active', csrf_token: 'current' }))
    .mockResolvedValueOnce(new Response(null, { status: 204 }));
  await createSessionTransport(request).signOut();
  expect(request.mock.calls[1]).toEqual([
    '/api/v1/session/logout',
    expect.objectContaining({
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRF-Token': 'current' },
    }),
  ]);
});
