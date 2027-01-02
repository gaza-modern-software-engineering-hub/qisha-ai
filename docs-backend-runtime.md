# Backend HTTP session runtime

For local integration, bind the existing M01 session service with
`qisha.composition.create_app(sessions=..., allowed_origins=(...))` and pass the
application to `qisha.composition.serve(app, host, port)`. The default listener
is `127.0.0.1:8000`. Use the existing PostgreSQL authority profile and
migrations under `infra/local/` for durable sessions. The database binding uses
the application and credential roles defined by INT-001.

| API | Method and path | JSON request | Success |
| --- | --- | --- | --- |
| S-01 | `GET /api/v1/session/csrf` | — | `200` with `csrf_token` |
| S-02 | `POST /api/v1/session` | `login_handle`, `password` | `200` with Session |
| S-03 | `POST /api/v1/session/mfa` | `factor_type`, `assertion` | `200` with Session |
| S-04 | `GET /api/v1/session` | — | `200` with Session |
| S-05 | `POST /api/v1/session/role-switch` | `role` | `200` with Session |
| S-06 | `POST /api/v1/session/reauth` | `password` and, when needed, `factor_type` and `assertion` | `200` with Session |
| S-07 | `POST /api/v1/session/logout` | — | `204` |
| S-08 | `POST /api/v1/session/revoke-others` | — | `204` |

The login handle is 3 to 64 ASCII letters, digits, dots, underscores, or
hyphens. The password is at most 256 characters and must be nonempty at sign-in.
Factor types are `totp` and `webauthn`. The binding determines the approved
factor type. Assertions are opaque strings of up to 4096 characters. The
account binding resolves the tenant. A Session has a `state` of `active` or
`mfa_pending`. Complete MFA before using routes that require an active session.

The pre-session and session cookies are host-bound, HttpOnly, and Secure.
Send the latest `csrf_token` as `X-CSRF-Token` with unsafe requests and use a
trusted request origin. Use a same-origin browser route to the backend and
replace the token after each successful session rotation.
S-08 requires fresh step-up authentication and leaves the requesting session
active. Session responses use `Cache-Control: no-store`. Errors use
`application/problem+json` with `type`, `title`, `status`, `code`, and
`request_id`. Use `Accept-Language` to select Arabic or English.

The production activation gates are an approved credential and identity binding,
HTTPS and trusted proxy configuration, and an approved authentication
rate-limit policy with generic `429` responses and `Retry-After`. The local
WSGI server is for integration testing.

S-04 revalidates the session and returns the current account projection,
including available roles and the tenant privacy label. The disposable database
labels its tenants L2 synthetic. S-04 serves the browser on the same origin and
declines explicitly foreign Fetch Metadata. It returns a CSRF token only when
`Sec-Fetch-Site` is `same-origin`, any supplied Origin is trusted and matches
the application origin, and the host-bound companion cookie matches the
current session's CSRF digest. The Secure, HttpOnly, SameSite=Strict companion
cookie rotates with the session and is cleared on logout. If an older session
has no companion cookie, its projection remains available and the user can sign
in again to recover a token after a reload.

The optional `retry_after` binding receives the WSGI environment, method and
path tuple, and the submitted login handle when available. It returns a positive
number of seconds or `None` to continue. Deployments must supply trusted source
attribution and the approved policy before enabling authentication.
