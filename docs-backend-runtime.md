# Backend runtime (Batch 1)
Run via the deployment binder script: it builds the app and calls
`qisha.composition.serve(app, host, port)`. The binder wires PostgreSQL (migrations in
`infra/local/`), the approved credential/identity ports, and module
profiles via `qisha.composition.create_app(sessions=..., import_app=...,
allowed_origins=(...))`. Without a binder the server refuses to start —
no fake authentication, no hardcoded users, no public registration.
Base URL: `http://127.0.0.1:8000`. Routes: GET /api/v1/session/csrf,
POST /api/v1/session, POST /api/v1/session/mfa, GET /api/v1/session,
POST /api/v1/session/role-switch, POST /api/v1/session/reauth,
POST /api/v1/session/logout, POST /api/v1/session/revoke-others, plus
M05 import/quarantine/trainees when `import_app` is bound.
Cookies: `__Host-qisha_pre_session` then `__Host-qisha_session`
(HttpOnly, Secure, SameSite=Strict); send `X-CSRF-Token` from the CSRF
response and an allowed `Origin` on unsafe requests. Errors:
`{"error":{"code","message","request_id"}}` in AR/EN by Accept-Language.
