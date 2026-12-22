-- S3-BL-020 aggregate export request metadata (disposable only).
-- The CSV itself is never stored: gov.export_request carries only
-- the export metadata and the sha256 of the streamed bytes, and
-- gov.export_audit_event carries the matching export.executed
-- audit event.  The only write path for the application role is
-- the security-definer gov.commit_export function, which inserts
-- both rows atomically in the caller's transaction after
-- validating the tenant session binding (app.current_tenant(),
-- migration 001 pattern), the same-tenant report snapshot
-- (migration 021) and the grant fields/scope/window.  Both tables
-- are append-only: UPDATE/DELETE are revoked and rejected by
-- trigger for every role including the owner.
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
CREATE SCHEMA IF NOT EXISTS gov AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE gov.export_request (
    tenant_id uuid NOT NULL,
    id text NOT NULL
        CHECK (id ~ '^export-[0-9a-f]{32}$'),
    actor_id uuid NOT NULL,
    report_snapshot_id text NOT NULL
        CHECK (report_snapshot_id ~ '^report-[0-9a-f]{32}$'),
    grant_id uuid NOT NULL,
    sha256 text NOT NULL
        CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    state text NOT NULL
        CHECK (state IN ('executed')),
    data_label text NOT NULL
        CHECK (data_label = 'SYNTHETIC L2'),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, report_snapshot_id)
        REFERENCES gov.report_snapshot (tenant_id, id)
);
CREATE TABLE gov.export_audit_event (
    tenant_id uuid NOT NULL,
    id text NOT NULL
        CHECK (id ~ '^export-audit-[0-9a-f]{32}$'),
    event_type text NOT NULL
        CHECK (event_type = 'export.executed'),
    actor_id uuid NOT NULL,
    export_request_id text NOT NULL,
    report_snapshot_id text NOT NULL
        CHECK (report_snapshot_id ~ '^report-[0-9a-f]{32}$'),
    grant_id uuid NOT NULL,
    sha256 text NOT NULL
        CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id)
    -- No FK to export_request: its KEY SHARE check would require
    -- owner UPDATE, defeating the append-only revoke below.  The
    -- guard trigger enforces the same matching-row integrity.
);
CREATE FUNCTION gov.guard_export_request()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, gov AS $$
BEGIN
    -- An export_request exists only for a same-tenant report
    -- snapshot; each executed export is a new row (no replay, no
    -- stored content, no uniqueness on report/grant/sha256).
    IF NOT EXISTS (
        SELECT 1 FROM gov.report_snapshot r
        WHERE r.tenant_id = NEW.tenant_id
          AND r.id = NEW.report_snapshot_id) THEN
        RAISE EXCEPTION 'export requires same-tenant report snapshot'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER export_request_guard
    BEFORE INSERT ON gov.export_request
    FOR EACH ROW EXECUTE FUNCTION gov.guard_export_request();
CREATE FUNCTION gov.require_export_audit_event()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, gov AS $$
BEGIN
    -- P10 pair completeness, checked at commit: no export_request
    -- may commit without its export.executed audit event carrying
    -- the same actor/report/grant/sha256, whoever inserted it.
    IF NOT EXISTS (
        SELECT 1 FROM gov.export_audit_event a
        WHERE a.tenant_id = NEW.tenant_id
          AND a.export_request_id = NEW.id
          AND a.actor_id = NEW.actor_id
          AND a.report_snapshot_id = NEW.report_snapshot_id
          AND a.grant_id = NEW.grant_id
          AND a.sha256 = NEW.sha256) THEN
        RAISE EXCEPTION 'export requires matching audit event'
            USING ERRCODE = '42501';
    END IF;
    RETURN NULL;
END $$;
CREATE FUNCTION gov.guard_export_audit_event()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, gov AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM gov.export_request r
        WHERE r.tenant_id = NEW.tenant_id
          AND r.id = NEW.export_request_id
          AND r.actor_id = NEW.actor_id
          AND r.report_snapshot_id = NEW.report_snapshot_id
          AND r.grant_id = NEW.grant_id
          AND r.sha256 = NEW.sha256) THEN
        RAISE EXCEPTION 'audit event requires matching export'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER export_audit_event_guard
    BEFORE INSERT ON gov.export_audit_event
    FOR EACH ROW EXECUTE FUNCTION gov.guard_export_audit_event();
CREATE CONSTRAINT TRIGGER export_request_requires_audit
    AFTER INSERT ON gov.export_request
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION gov.require_export_audit_event();
CREATE FUNCTION gov.reject_export_change()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'export records are append-only'
        USING ERRCODE = '42501';
END $$;
CREATE TRIGGER export_request_immutable
    BEFORE UPDATE OR DELETE ON gov.export_request
    FOR EACH ROW EXECUTE FUNCTION gov.reject_export_change();
CREATE TRIGGER export_audit_event_immutable
    BEFORE UPDATE OR DELETE ON gov.export_audit_event
    FOR EACH ROW EXECUTE FUNCTION gov.reject_export_change();
ALTER TABLE gov.export_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.export_request FORCE ROW LEVEL SECURITY;
ALTER TABLE gov.export_audit_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.export_audit_event FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON gov.export_request FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY owner_all ON gov.export_request
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE POLICY tenant ON gov.export_audit_event FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY owner_all ON gov.export_audit_event
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE FUNCTION gov.commit_export(
    p_tenant_id uuid,
    p_export_id text,
    p_actor_id uuid,
    p_report_snapshot_id text,
    p_grant_id uuid,
    p_sha256 text,
    p_grant_scope jsonb,
    p_valid_from timestamptz,
    p_valid_to timestamptz,
    p_session_proof text
) RETURNS TABLE (export_id text, audit_id text,
                 created_at timestamptz)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, gov AS $$
DECLARE
    snapshot gov.report_snapshot%ROWTYPE;
    actor record;
    assignment_record core.staff_assignment%ROWTYPE;
    canonical gov.scoped_grant%ROWTYPE;
    new_audit_id text := 'export-audit-'
        || replace(gen_random_uuid()::text, '-', '');
    committed_at timestamptz := clock_timestamp();
BEGIN
    -- Only the non-owner application role, bound to this tenant
    -- by the trusted session proof, may commit an export.
    IF session_user <> 'qisha_app'
       OR app.current_tenant() IS DISTINCT FROM p_tenant_id THEN
        RAISE EXCEPTION 'export tenant session binding required'
            USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(p_session_proof);
    IF NOT FOUND OR actor.tenant_id IS DISTINCT FROM p_tenant_id
       OR actor.user_id IS DISTINCT FROM p_actor_id
       OR actor.active_role IS DISTINCT FROM 'MEOfficer'
       OR actor.fresh_step_up IS DISTINCT FROM true THEN
        RAISE EXCEPTION 'current stepped-up export actor required'
            USING ERRCODE = '42501';
    END IF;
    -- Hold the canonical row through commit; concurrent revocation
    -- must serialize with release metadata, never trust binder facts.
    SELECT g.* INTO canonical FROM gov.scoped_grant g
    JOIN audit.governance_authority_event e
      ON (e.tenant_id,e.authority_id,e.id,e.actor_id,e.event_type)
       = (g.tenant_id,g.id,g.audit_ref,g.approved_by,'grant.approved')
    WHERE g.tenant_id=p_tenant_id AND g.id=p_grant_id
    FOR SHARE OF g;
    IF NOT FOUND OR canonical.subject_user_id IS DISTINCT FROM actor.user_id
       OR canonical.grantee_role IS DISTINCT FROM actor.active_role
       OR canonical.grant_type IS DISTINCT FROM 'aggregate_export'
       OR canonical.resource IS DISTINCT FROM 'R23'
       OR canonical.purpose_code IS DISTINCT FROM 'AGGREGATE_EXPORT'
       OR canonical.revoked_at IS NOT NULL
       OR NOT canonical.validity @> clock_timestamp()
       OR canonical.approved_by IN (canonical.subject_user_id, canonical.requested_by)
       OR lower(canonical.validity) IS DISTINCT FROM p_valid_from
       OR upper(canonical.validity) IS DISTINCT FROM p_valid_to
       OR jsonb_strip_nulls(jsonb_build_object(
            'program_id',canonical.program_id,'cohort_id',canonical.cohort_id,
            'group_id',canonical.group_id)) IS DISTINCT FROM p_grant_scope
       -- Current report snapshots identify cohorts, not groups.
       -- A group grant cannot authorize a cohort-wide projection.
       OR canonical.group_id IS NOT NULL THEN
        RAISE EXCEPTION 'canonical export authority required'
            USING ERRCODE = '42501';
    END IF;
    SELECT * INTO snapshot FROM gov.report_snapshot r
    WHERE r.tenant_id = p_tenant_id
      AND r.id = p_report_snapshot_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'export requires same-tenant report snapshot'
            USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.cohort c
        WHERE c.tenant_id=p_tenant_id AND c.id::text=snapshot.cohort_id
          AND c.program_id=canonical.program_id)
       OR (canonical.cohort_id IS NOT NULL
           AND canonical.cohort_id::text IS DISTINCT FROM snapshot.cohort_id)
 THEN
        RAISE EXCEPTION 'export report scope mismatch'
            USING ERRCODE = '42501';
    END IF;
    IF p_grant_id IS NULL OR p_actor_id IS NULL
       OR jsonb_typeof(p_grant_scope) IS DISTINCT FROM 'object'
       OR p_grant_scope - 'program_id' - 'cohort_id' - 'group_id'
            <> '{}'::jsonb
       OR NOT (p_grant_scope ? 'program_id')
       OR (p_grant_scope ->> 'program_id') IS NULL
       OR (p_grant_scope ->> 'program_id')
            !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
       OR ((p_grant_scope ->> 'cohort_id') IS NOT NULL
           AND ((p_grant_scope ->> 'cohort_id')
                !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
                OR lower(p_grant_scope ->> 'cohort_id')
                    <> lower(snapshot.cohort_id)))
       OR ((p_grant_scope ->> 'group_id') IS NOT NULL
           AND (p_grant_scope ->> 'group_id')
                !~ '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$')
       OR p_valid_from IS NULL OR p_valid_to IS NULL
       OR NOT (p_valid_from <= committed_at
               AND committed_at < p_valid_to) THEN
        RAISE EXCEPTION 'export grant fields invalid or window closed'
            USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM int001_private.session_scope(
        actor.tenant_id,actor.session_id,canonical.program_id,
        snapshot.cohort_id::uuid,NULL)) THEN
        RAISE EXCEPTION 'export role scope no longer covers report'
            USING ERRCODE = '42501';
    END IF;
    SELECT a.* INTO assignment_record FROM core.staff_assignment a
      WHERE (a.tenant_id,a.user_id,a.program_id,a.cohort_id,a.duty)
        = (actor.tenant_id,actor.user_id,canonical.program_id,
           snapshot.cohort_id::uuid,'me')
        AND a.group_id IS NULL AND a.revoked_at IS NULL
        AND a.validity @> clock_timestamp()
      FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'current cohort ME assignment required'
            USING ERRCODE = '42501';
    END IF;
    -- Time is sampled again after every authority lock has been acquired.
    SELECT * INTO actor FROM app.lock_int001_session(p_session_proof);
    IF NOT FOUND OR actor.user_id IS DISTINCT FROM p_actor_id
       OR actor.active_role IS DISTINCT FROM 'MEOfficer'
       OR actor.tenant_id IS DISTINCT FROM p_tenant_id
       OR actor.fresh_step_up IS DISTINCT FROM true
       OR NOT canonical.validity @> clock_timestamp()
       OR NOT assignment_record.validity @> clock_timestamp()
       OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(
           actor.tenant_id,actor.session_id,canonical.program_id,
           snapshot.cohort_id::uuid,NULL)) THEN
        RAISE EXCEPTION 'export authority expired while acquiring locks'
            USING ERRCODE = '42501';
    END IF;
    INSERT INTO gov.export_request (
        tenant_id, id, actor_id, report_snapshot_id, grant_id,
        sha256, state, data_label, created_at)
    VALUES (p_tenant_id, p_export_id, p_actor_id,
            p_report_snapshot_id, p_grant_id, p_sha256,
            'executed', 'SYNTHETIC L2', committed_at);
    INSERT INTO gov.export_audit_event (
        tenant_id, id, event_type, actor_id, export_request_id,
        report_snapshot_id, grant_id, sha256, occurred_at)
    VALUES (p_tenant_id, new_audit_id, 'export.executed',
            p_actor_id, p_export_id, p_report_snapshot_id,
            p_grant_id, p_sha256, committed_at);
    RETURN QUERY SELECT p_export_id, new_audit_id, committed_at;
END $$;
REVOKE ALL ON gov.export_request, gov.export_audit_event FROM PUBLIC;
REVOKE UPDATE, DELETE, TRUNCATE
    ON gov.export_request, gov.export_audit_event
    FROM qisha_app, qisha_f05_03_owner;
-- Explicit owner SELECT/INSERT (the commit function runs as the
-- owner; FK checks need SELECT) without UPDATE/DELETE/TRUNCATE.
GRANT SELECT, INSERT ON gov.export_request, gov.export_audit_event
    TO qisha_f05_03_owner;
REVOKE ALL ON FUNCTION gov.commit_export(
    uuid, text, uuid, text, uuid, text, jsonb,
    timestamptz, timestamptz, text) FROM PUBLIC;
GRANT USAGE ON SCHEMA gov TO qisha_app;
GRANT SELECT ON gov.export_request, gov.export_audit_event
    TO qisha_app;
GRANT EXECUTE ON FUNCTION gov.commit_export(
    uuid, text, uuid, text, uuid, text, jsonb,
    timestamptz, timestamptz, text) TO qisha_app;
RESET ROLE;
