-- Local L2 typed definition slice. Apply with psql -1 on the disposable
-- F05-03 loopback database, after migrations 001-003.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE SCHEMA IF NOT EXISTS defs AUTHORIZATION qisha_f05_03_owner;
CREATE SCHEMA IF NOT EXISTS audit AUTHORIZATION qisha_f05_03_owner;
ALTER SCHEMA defs OWNER TO qisha_f05_03_owner;
ALTER SCHEMA audit OWNER TO qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

-- Bind each disposable M01 proof to one principal, never tenant alone.
ALTER TABLE f05_03_private.session_grant ADD COLUMN definition_actor uuid,
    ADD COLUMN definition_role text, ADD COLUMN definition_epoch bigint,
    ADD COLUMN definition_session bytea;

CREATE FUNCTION app.lock_definition_actor(actor uuid, active_role text, epoch bigint, sid bytea)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT true FROM f05_03_private.current_binding() b
    JOIN f05_03_private.session_grant g ON g.digest=b.digest AND g.tenant_id=b.tenant_id
    WHERE g.tenant_id=app.current_tenant() AND g.login_role=session_user
      AND g.definition_actor=actor AND g.definition_role=active_role
      AND g.definition_epoch=epoch AND g.definition_session=sid
      AND g.revoked_at IS NULL AND g.expires_at > clock_timestamp()
    FOR SHARE OF g
$$;
REVOKE ALL ON FUNCTION app.lock_definition_actor(uuid,text,bigint,bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.lock_definition_actor(uuid,text,bigint,bytea) TO qisha_app;

-- Shared version envelope, including the original skill rows.
CREATE TABLE defs.skill_version (
    kind text NOT NULL DEFAULT 'skills' CHECK (
        kind IN ('skills', 'instruments', 'skill-maps', 'targets', 'attempt-policies')
    ),
    supersedes_id uuid,
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid,
    group_id uuid,
    namespace text NOT NULL CHECK (length(namespace) BETWEEN 1 AND 60),
    code text NOT NULL CHECK (length(code) BETWEEN 1 AND 60),
    def_version text NOT NULL CHECK (length(def_version) BETWEEN 1 AND 20),
    status text NOT NULL CHECK (status IN ('draft', 'submitted', 'approved', 'retired', 'rejected')),
    content jsonb NOT NULL,
    content_canonical text NOT NULL,
    content_sha256 text CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    drafted_by uuid NOT NULL,
    approved_by uuid,
    version integer NOT NULL CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, supersedes_id) REFERENCES defs.skill_version(tenant_id, id),
    UNIQUE NULLS NOT DISTINCT (
        tenant_id, program_id, cohort_id, group_id, kind, namespace, code, def_version
    ),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program(tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id)
        REFERENCES core.cohort(tenant_id, program_id, id),
    CHECK (group_id IS NULL OR cohort_id IS NOT NULL),
    CHECK (content = content_canonical::jsonb),
    CHECK (
        (status IN ('draft', 'submitted', 'rejected') AND approved_by IS NULL AND content_sha256 IS NULL)
        OR (status IN ('approved', 'retired') AND approved_by IS NOT NULL AND content_sha256 IS NOT NULL
            AND approved_by <> drafted_by)
    )
);

-- ISO dates are ordered as YYYYMMDD. Half-open windows allow adjacent targets.
ALTER TABLE defs.skill_version ADD CONSTRAINT approved_target_window
    EXCLUDE USING gist (
        tenant_id WITH =, program_id WITH =,
        (coalesce(cohort_id, '00000000-0000-0000-0000-000000000000'::uuid)) WITH =,
        (coalesce(group_id, '00000000-0000-0000-0000-000000000000'::uuid)) WITH =,
        ((content->>'skill_version_id')::uuid) WITH =,
        (int4range(replace(content->>'valid_from', '-', '')::integer,
                   replace(content->>'valid_until', '-', '')::integer, '[)')) WITH &&
    ) WHERE (kind = 'targets' AND status = 'approved');

CREATE TABLE audit.audit_event (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id text NOT NULL,
    occurred_at timestamptz NOT NULL,
    event_type text NOT NULL,
    actor_id text,
    actor_role text,
    resource_type text,
    resource_id text,
    action text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('succeeded', 'failed', 'permitted', 'denied')),
    reason_code text,
    policy_version text,
    reference text,
    before_reference text,
    after_reference text,
    coi_result text,
    versions text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (tenant_id, id)
);

CREATE TABLE defs.definition_approval (
    tenant_id uuid NOT NULL,
    artifact_type text NOT NULL CHECK (artifact_type IN ('skills', 'instruments', 'skill-maps', 'targets', 'attempt-policies')),
    artifact_id uuid NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    drafted_by uuid NOT NULL,
    approved_by uuid NOT NULL,
    audit_ref text NOT NULL,
    PRIMARY KEY (tenant_id, artifact_type, artifact_id),
    CHECK (drafted_by <> approved_by),
    FOREIGN KEY (tenant_id, artifact_id) REFERENCES defs.skill_version(tenant_id, id),
    FOREIGN KEY (tenant_id, audit_ref) REFERENCES audit.audit_event(tenant_id, id)
);

CREATE TABLE defs.definition_replay (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    actor_id uuid NOT NULL,
    auth_epoch integer NOT NULL CHECK (auth_epoch > 0),
    operation text NOT NULL CHECK (operation IN ('D-02', 'D-09')),
    key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
    request_digest bytea NOT NULL CHECK (octet_length(request_digest) = 32),
    resource_id uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, actor_id, auth_epoch, operation, key_digest, expires_at),
    FOREIGN KEY (tenant_id, resource_id) REFERENCES defs.skill_version(tenant_id, id)
);

CREATE FUNCTION app.guard_skill_definition_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Skill definition versions cannot be deleted' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR NEW.version <> 1
           OR NEW.content_sha256 IS NOT NULL OR NEW.approved_by IS NOT NULL THEN
            RAISE EXCEPTION 'Skill versions must begin as drafts' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (OLD.kind, OLD.supersedes_id) IS DISTINCT FROM (NEW.kind, NEW.supersedes_id)
       OR (NEW.tenant_id, NEW.id, NEW.program_id, NEW.cohort_id, NEW.group_id,
           NEW.namespace, NEW.code, NEW.def_version, NEW.drafted_by)
          IS DISTINCT FROM
          (OLD.tenant_id, OLD.id, OLD.program_id, OLD.cohort_id, OLD.group_id,
           OLD.namespace, OLD.code, OLD.def_version, OLD.drafted_by)
       OR NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'Skill definition version is immutable or stale' USING ERRCODE = '23514';
    END IF;
    IF OLD.status = 'draft' AND NEW.status = 'draft' THEN
        IF NEW.approved_by IS NOT NULL OR NEW.content_sha256 IS NOT NULL THEN
            RAISE EXCEPTION 'Drafts cannot carry approval data' USING ERRCODE = '23514';
        END IF;
    ELSIF OLD.status = 'draft' AND NEW.status = 'submitted' THEN
        IF NEW.content IS DISTINCT FROM OLD.content
           OR NEW.content_canonical IS DISTINCT FROM OLD.content_canonical
           OR NEW.approved_by IS NOT NULL OR NEW.content_sha256 IS NOT NULL THEN
            RAISE EXCEPTION 'Submission cannot change skill content' USING ERRCODE = '23514';
        END IF;
    ELSIF (OLD.status, NEW.status) IN (('submitted', 'rejected'), ('approved', 'retired')) THEN
        IF (NEW.content, NEW.content_canonical, NEW.approved_by, NEW.content_sha256)
           IS DISTINCT FROM (OLD.content, OLD.content_canonical, OLD.approved_by, OLD.content_sha256) THEN
            RAISE EXCEPTION 'Decision cannot change content or approval' USING ERRCODE = '23514';
        END IF;
    ELSIF OLD.status = 'submitted' AND NEW.status = 'approved' THEN
        IF NEW.content_sha256 <> encode(sha256(convert_to(NEW.content_canonical, 'UTF8')), 'hex') THEN
            RAISE EXCEPTION 'Definition fingerprint mismatch' USING ERRCODE = '23514';
        END IF;
        IF NEW.content IS DISTINCT FROM OLD.content
           OR NEW.content_canonical IS DISTINCT FROM OLD.content_canonical
           OR NEW.content_sha256 IS NULL OR NEW.approved_by IS NULL
           OR NEW.approved_by = NEW.drafted_by THEN
            RAISE EXCEPTION 'Approval must preserve content and independent authorship'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        RAISE EXCEPTION 'Invalid skill definition state transition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER skill_definition_version_guard
    BEFORE INSERT OR UPDATE OR DELETE ON defs.skill_version
    FOR EACH ROW EXECUTE FUNCTION app.guard_skill_definition_version();

CREATE FUNCTION app.require_skill_definition_approval() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM defs.definition_approval AS approval
        WHERE (approval.tenant_id, approval.artifact_type, approval.artifact_id,
               approval.content_sha256, approval.drafted_by, approval.approved_by)
            = (NEW.tenant_id, NEW.kind, NEW.id, NEW.content_sha256,
               NEW.drafted_by, NEW.approved_by)
    ) THEN
        RAISE EXCEPTION 'Approved skill version requires its immutable approval record'
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER skill_definition_approval_required
    AFTER INSERT OR UPDATE ON defs.skill_version
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.status = 'approved')
    EXECUTE FUNCTION app.require_skill_definition_approval();

CREATE FUNCTION app.reject_skill_definition_audit_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION 'M12 audit events are append-only' USING ERRCODE = '42501';
END;
$$;

CREATE TRIGGER skill_definition_audit_immutable
    BEFORE UPDATE OR DELETE ON audit.audit_event
    FOR EACH ROW EXECUTE FUNCTION app.reject_skill_definition_audit_change();
CREATE TRIGGER skill_definition_approval_immutable
    BEFORE UPDATE OR DELETE ON defs.definition_approval
    FOR EACH ROW EXECUTE FUNCTION app.reject_skill_definition_audit_change();

ALTER TABLE defs.skill_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.skill_version FORCE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_approval ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_approval FORCE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_replay ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_replay FORCE ROW LEVEL SECURITY;
ALTER TABLE audit.audit_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.audit_event FORCE ROW LEVEL SECURITY;

CREATE POLICY skill_version_app ON defs.skill_version TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY definition_approval_app ON defs.definition_approval TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY definition_replay_app ON defs.definition_replay TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY audit_event_app ON audit.audit_event TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());

GRANT USAGE ON SCHEMA defs, audit TO qisha_app;
GRANT SELECT, INSERT, UPDATE ON defs.skill_version TO qisha_app;
GRANT SELECT, INSERT ON defs.definition_approval, defs.definition_replay, audit.audit_event TO qisha_app;

RESET ROLE;
