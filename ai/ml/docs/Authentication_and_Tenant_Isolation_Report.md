# Authentication, authorisation and tenant isolation

## Token contract
`Authorization: Bearer <JWT>`. Required claims: `iss`, `aud`, `sub`, `iat`, `exp`, `tenant_id`, `roles` (claim names for the last two are configurable). Signature: asymmetric algorithm with a public key or JWKS file (`ML_AUTH_MODE=jwt`). The service issues no production tokens and manages no users. No real identity provider has been connected.

`ML_AUTH_MODE=dev` (HS256 shared secret) exists for local work only; start-up is refused when `ML_ENV=production`, and an unset `ML_ENV` means production.

## Roles (only from the signed token; unknown roles are ignored)
| Permission | institution_requester | institution_reviewer | platform_reviewer |
|---|---|---|---|
| ingest data, build dataset, request training, predict | yes | no | no |
| configure institution | yes | yes | yes |
| approve / activate / rollback / reject / retire / revoke model, revoke data | no | yes | yes |
| monitoring | yes | yes | yes |
| reads | yes | yes | yes |

The requester of a training run cannot approve, activate or roll back its model. The same reviewer may approve and then activate (unchanged v1.21 limitation).

## Isolation
1. Tenant comes only from the token. A different tenant in the path is 403 and audited; bodies reject unknown fields; a record naming another tenant is denied and its batch rolled back.
2. PostgreSQL row-level security, FORCED, on every table with `tenant_id`; API and worker log in as non-superuser, no-BYPASSRLS roles; without a tenant setting no row is visible. The worker alone may see all rows of `jobs`.
3. Artifacts are stored in per-tenant directories.
4. No code path reads another tenant's rows for training.

**Limit:** row-level security is keyed on a setting the application sets. It protects against query mistakes, not against a compromised service process or database superuser. TLS termination, rate limiting, token revocation lists and secret management belong to the deployment and are not provided.
