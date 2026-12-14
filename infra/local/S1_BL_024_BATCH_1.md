# S1-BL-024 batch 1 verification scope

The local M03 HTTP handler binds P-01 and P-03 under /api/v1/programs,
P-06 under /api/v1/programs/{id}/cohorts, and P-08 under /api/v1/cohorts/{id}.
It consumes an opaque session cookie and obtains tenant and read scope from the
server-supplied resolver. Scoped, tenant-keyed lookups precede pagination and
detail serialization. The handler signs continuation cursors for its lifetime
and binds them to the authenticated session, tenant, route and status filter.
Each request resolves and snapshots current scope. Continuations reapply that
scope to rows after the prior page boundary. Start a new traversal to include
newly authorized rows that sort before that boundary.
On detail success, the ETag represents the resource version and projection.
The per-request correlation ID is omitted from the ETag calculation.
W04-03 specifies detail ETags for optimistic concurrency on writes. These GET
routes return a fresh no-store representation after authorization, including
requests with If-None-Match.

The HTTP contract tests call the handler directly with method, request
target, headers and a decoded body. An in-memory session resolver stands in
for M01 authentication and M02 read authority. The program and cohort tables
are in-memory mappings populated with newly authored L2 synthetic values. They
reuse the F05-03 collision pattern and identifiers and add rows to distinguish
absent, other-tenant and same-tenant out-of-scope requests. The tests compare
the resulting status, headers and sanitized problem body in Arabic and English.
The correlation IDs are distinct per request and fixed in length.
The resolver uses None for absent or invalid sessions. A resolver failure or
invalid authority context produces a sanitized unavailable response. Scope
withdrawal is exercised by returning changed fixture permissions for the same
cookie. Tenant-keyed fixtures establish row provenance, and a supplied row
tenant must agree with its key. The tests also exercise malformed fixture
projections, cohort parent checks, and signed continuation boundaries.

The server adapter and actual request serialization are outside this local
check. The next integration batch connects the handler to validated M01 sessions
and current S1-BL-023 permissions. It verifies grant revocation, scoped queries
on a real PostgreSQL connection pool with RLS, and response parity at the HTTP
boundary. It also checks effective authorization for each role and establishes
the server's shared cursor-key and rate-control configuration.
