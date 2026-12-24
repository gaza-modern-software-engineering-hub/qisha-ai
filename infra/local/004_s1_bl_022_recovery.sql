-- S1-BL-022 Batch 3 standalone L2 recovery schema. Apply to the disposable test database with psql -1.
DO $$
BEGIN
    IF current_database() <> 'qisha_s1_bl_022_batch3_test'
       OR current_setting('cluster_name') <> 'qisha_s1_bl_022_batch3_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use the disposable S1-BL-022 Batch 3 loopback database';
    END IF;
END;
$$;

CREATE ROLE qisha_batch3_tenant NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE qisha_batch3_discovery NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE ROLE qisha_batch3_proof_reader NOLOGIN NOSUPERUSER NOBYPASSRLS;
CREATE SCHEMA core;
CREATE SCHEMA auth;
CREATE SCHEMA audit;
REVOKE ALL ON SCHEMA core, auth, audit, public FROM PUBLIC;
REVOKE TEMP ON DATABASE qisha_s1_bl_022_batch3_test FROM PUBLIC;

CREATE TABLE auth.disposable_identity (system_id text NOT NULL);
INSERT INTO auth.disposable_identity SELECT system_identifier::text FROM pg_control_system();

CREATE TABLE core.user_account (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    scope_ref jsonb NOT NULL CHECK (jsonb_typeof(scope_ref) = 'object'),
    account_version bigint NOT NULL CHECK (account_version > 0),
    auth_epoch bigint NOT NULL CHECK (auth_epoch > 0),
    password_hash text NOT NULL CHECK (password_hash <> ''),
    first_activation_ref uuid,
    first_activation_version bigint CHECK (first_activation_version > 0),
    first_activation_at timestamptz,
    never_activated_ref uuid,
    never_activated_version bigint CHECK (never_activated_version > 0),
    never_activated_at timestamptz,
    institutional_delivery_approved boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, id),
    CHECK (
        (first_activation_ref IS NOT NULL
            AND first_activation_version IS NOT NULL AND first_activation_at IS NOT NULL
            AND never_activated_ref IS NULL
            AND never_activated_version IS NULL AND never_activated_at IS NULL)
        OR
        (never_activated_ref IS NOT NULL
            AND never_activated_version IS NOT NULL AND never_activated_at IS NOT NULL
            AND first_activation_ref IS NULL
            AND first_activation_version IS NULL AND first_activation_at IS NULL)
    )
);

CREATE TABLE core.session (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    auth_epoch bigint NOT NULL CHECK (auth_epoch > 0),
    revoked_at timestamptz,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, user_id) REFERENCES core.user_account (tenant_id, id)
);
CREATE INDEX session_unrevoked_subject ON core.session (tenant_id, user_id) WHERE revoked_at IS NULL;

CREATE TABLE audit.event (
    id uuid PRIMARY KEY,
    tenant_id uuid,
    occurred_at timestamptz NOT NULL,
    event_type text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('succeeded', 'denied', 'failed', 'permitted')),
    resource_ref uuid,
    actor_ref uuid,
    actor_role text,
    resource_type text NOT NULL,
    action text NOT NULL,
    reason_code text,
    policy_version text NOT NULL,
    reference text,
    before_reference text,
    after_reference text,
    coi_result text,
    versions text[] NOT NULL,
    UNIQUE (tenant_id, id)
);

CREATE TABLE auth.recovery_request (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    requester_ref uuid NOT NULL,
    subject_ref uuid NOT NULL,
    binding jsonb NOT NULL CHECK (jsonb_typeof(binding) = 'object'),
    expires_at timestamptz NOT NULL,
    version_tag text NOT NULL,
    state text NOT NULL CHECK (state IN (
        'pending', 'approved', 'rejected', 'issued', 'revoked', 'redeemed', 'expired'
    )),
    decision_reason text,
    decided_by uuid,
    decided_at timestamptz,
    authority_ref text,
    approver_epoch bigint CHECK (approver_epoch > 0),
    revocation_reason text,
    audit_ref uuid NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, id, subject_ref),
    FOREIGN KEY (tenant_id, subject_ref) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, audit_ref) REFERENCES audit.event (tenant_id, id)
        DEFERRABLE INITIALLY DEFERRED
);
CREATE UNIQUE INDEX recovery_pending_subject
    ON auth.recovery_request (tenant_id, subject_ref) WHERE state = 'pending';
CREATE INDEX recovery_issued_subject
    ON auth.recovery_request (tenant_id, subject_ref, expires_at DESC) WHERE state = 'issued';

CREATE TABLE auth.recovery_verifier (
    tenant_id uuid NOT NULL,
    recovery_request_id uuid NOT NULL,
    keyed_verifier bytea NOT NULL CHECK (octet_length(keyed_verifier) = 32),
    issued_at timestamptz NOT NULL,
    requester_epoch bigint NOT NULL CHECK (requester_epoch > 0),
    consumed_at timestamptz CHECK (consumed_at >= issued_at),
    revoked_at timestamptz CHECK (revoked_at >= issued_at),
    PRIMARY KEY (tenant_id, recovery_request_id),
    FOREIGN KEY (tenant_id, recovery_request_id) REFERENCES auth.recovery_request (tenant_id, id),
    CHECK (consumed_at IS NULL OR revoked_at IS NULL)
);

CREATE TABLE auth.recovery_proof (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    request_ref uuid NOT NULL,
    subject_ref uuid NOT NULL,
    scope_ref jsonb NOT NULL CHECK (jsonb_typeof(scope_ref) = 'object'),
    context_digest text NOT NULL UNIQUE CHECK (context_digest ~ '^[0-9a-f]{64}$'),
    keyed_verifier text NOT NULL CHECK (keyed_verifier ~ '^[0-9a-f]{64}$'),
    csrf_digest text NOT NULL CHECK (csrf_digest ~ '^[0-9a-f]{64}$'),
    proof_key_version integer NOT NULL CHECK (proof_key_version > 0),
    origin_binding text NOT NULL CHECK (origin_binding <> ''),
    purpose text NOT NULL CHECK (purpose IN ('recovery_code', 'activation_code')),
    authority_epoch bigint NOT NULL CHECK (authority_epoch > 0),
    issued_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > issued_at),
    consumed_at timestamptz CHECK (consumed_at >= issued_at AND consumed_at < expires_at),
    revoked_at timestamptz CHECK (revoked_at >= issued_at),
    audit_ref uuid,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, request_ref, subject_ref)
        REFERENCES auth.recovery_request (tenant_id, id, subject_ref),
    FOREIGN KEY (tenant_id, audit_ref) REFERENCES audit.event (tenant_id, id)
        DEFERRABLE INITIALLY DEFERRED,
    CHECK (consumed_at IS NULL OR (revoked_at IS NULL AND audit_ref IS NOT NULL))
);
CREATE UNIQUE INDEX recovery_unused_proof
    ON auth.recovery_proof (tenant_id, request_ref, purpose)
    WHERE revoked_at IS NULL AND consumed_at IS NULL;

CREATE TABLE auth.idempotency_receipt (
    tenant_id uuid NOT NULL,
    actor_ref uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('create', 'issue')),
    key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
    request_digest bytea NOT NULL CHECK (octet_length(request_digest) = 32),
    receipt_ref uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, actor_ref, operation, key_digest),
    FOREIGN KEY (tenant_id, receipt_ref) REFERENCES auth.recovery_request (tenant_id, id)
);

-- The harness provisions restricted logins named qisha_b3_t_<tenant UUID without hyphens>.
-- Only an administrator can provision membership. RLS binds to session_user, so
-- SET ROLE and caller-controlled settings cannot switch the tenant.
GRANT USAGE ON SCHEMA core, auth, audit TO qisha_batch3_tenant;
GRANT USAGE ON SCHEMA auth, audit TO qisha_batch3_discovery;
GRANT USAGE ON SCHEMA auth TO qisha_batch3_proof_reader;
GRANT SELECT ON auth.disposable_identity TO qisha_batch3_tenant, qisha_batch3_discovery;
GRANT SELECT (tenant_id, id, scope_ref, account_version, auth_epoch, institutional_delivery_approved,
              first_activation_ref, first_activation_version, first_activation_at,
              never_activated_ref, never_activated_version, never_activated_at)
    ON core.user_account TO qisha_batch3_tenant;
GRANT SELECT (tenant_id, id, user_id, revoked_at) ON core.session TO qisha_batch3_tenant;
GRANT SELECT ON auth.recovery_request, auth.recovery_verifier, auth.recovery_proof,
    auth.idempotency_receipt TO qisha_batch3_tenant;
GRANT UPDATE (password_hash, account_version, auth_epoch) ON core.user_account TO qisha_batch3_tenant;
GRANT UPDATE (revoked_at) ON core.session TO qisha_batch3_tenant;
GRANT INSERT ON auth.recovery_request, auth.recovery_verifier, auth.idempotency_receipt,
    audit.event TO qisha_batch3_tenant;
GRANT UPDATE (version_tag, state, decision_reason, decided_by, decided_at, authority_ref,
              approver_epoch, revocation_reason, audit_ref) ON auth.recovery_request TO qisha_batch3_tenant;
GRANT UPDATE (consumed_at, revoked_at) ON auth.recovery_verifier TO qisha_batch3_tenant;
GRANT UPDATE (consumed_at, audit_ref) ON auth.recovery_proof TO qisha_batch3_tenant;
GRANT INSERT ON audit.event TO qisha_batch3_discovery;

DO $$
DECLARE
    protected_table regclass;
BEGIN
    FOREACH protected_table IN ARRAY ARRAY[
        'core.user_account', 'core.session', 'auth.recovery_request',
        'auth.recovery_verifier', 'auth.recovery_proof', 'auth.idempotency_receipt', 'audit.event'
    ]::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', protected_table);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', protected_table);
        EXECUTE format($policy$CREATE POLICY recovery_tenant ON %s TO qisha_batch3_tenant
            USING (session_user::text = 'qisha_b3_t_' || replace(tenant_id::text, '-', ''))$policy$,
            protected_table);
    END LOOP;
END;
$$;

-- This login may independently record only tenant-blind denial or failure facts.
-- It has no direct read access to proof or tenant payload tables.
CREATE POLICY recovery_blind_audit ON audit.event FOR INSERT
    TO qisha_batch3_discovery, qisha_batch3_tenant WITH CHECK (
        tenant_id IS NULL AND resource_ref IS NULL AND actor_ref IS NULL AND actor_role IS NULL
        AND reference IS NULL AND before_reference IS NULL AND after_reference IS NULL
        AND coi_result IS NULL AND cardinality(versions) = 0
        AND action = event_type AND resource_type = 'R02'
        AND (event_type, outcome, reason_code) IN (
            ('user.recovery_denied', 'denied', 'invalid_recovery_credentials'),
            ('user.recovery_failed', 'failed', 'storage_unavailable')
        )
    );

GRANT SELECT (id, tenant_id, request_ref, subject_ref, scope_ref, context_digest, keyed_verifier,
              csrf_digest, origin_binding, purpose, authority_epoch, issued_at, expires_at,
              consumed_at, revoked_at, proof_key_version)
    ON auth.recovery_proof TO qisha_batch3_proof_reader;
CREATE POLICY recovery_opaque_lookup ON auth.recovery_proof FOR SELECT
    TO qisha_batch3_proof_reader USING (true);
CREATE FUNCTION auth.discover_recovery_proof(context_key text, origin text, checked_at timestamptz)
RETURNS TABLE (id uuid, tenant_id uuid, request_ref uuid, subject_ref uuid, scope_ref jsonb,
               keyed_verifier text, csrf_digest text, purpose text, authority_epoch bigint,
               issued_at timestamptz, expires_at timestamptz)
LANGUAGE sql STABLE STRICT SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT p.id, p.tenant_id, p.request_ref, p.subject_ref, p.scope_ref, p.keyed_verifier,
           p.csrf_digest, p.purpose, p.authority_epoch, p.issued_at, p.expires_at
      FROM auth.recovery_proof AS p
     WHERE p.context_digest = context_key AND p.origin_binding = origin AND p.proof_key_version = 1
       AND p.consumed_at IS NULL AND p.revoked_at IS NULL
       AND p.issued_at <= checked_at AND p.expires_at > checked_at;
$$;
ALTER FUNCTION auth.discover_recovery_proof(text, text, timestamptz) OWNER TO qisha_batch3_proof_reader;
REVOKE ALL ON FUNCTION auth.discover_recovery_proof(text, text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION auth.discover_recovery_proof(text, text, timestamptz) TO qisha_batch3_discovery;
