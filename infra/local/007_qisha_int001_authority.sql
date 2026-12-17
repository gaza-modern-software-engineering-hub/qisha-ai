-- Durable authority for the integrated, disposable L2 PostgreSQL profile.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use the disposable F05-03 loopback database';
    END IF;
END;
$$;

CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;
CREATE SCHEMA gov AUTHORIZATION qisha_f05_03_owner;
CREATE SCHEMA int001_private AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

-- M03 owns the group directory. Scope-bearing keys prevent a staff duty
-- or roster from using a group belonging to another program or cohort.
CREATE TABLE core.cohort_group (
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    id uuid NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, program_id, cohort_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id)
        REFERENCES core.cohort (tenant_id, program_id, id)
);

-- M01 account/session authority. Store only token digests in this profile.
CREATE TABLE core.user_account (
    tenant_id uuid NOT NULL REFERENCES core.tenant (id),
    id uuid NOT NULL,
    auth_epoch bigint NOT NULL CHECK (auth_epoch > 0),
    active boolean NOT NULL,
    PRIMARY KEY (tenant_id, id)
);

-- M02 current role and grant facts. Approval provenance stays on the same
-- durable record as the scoped, dated authority that it established.
CREATE TABLE gov.role_assignment (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('OrgAdmin', 'TrainingManager', 'Trainer', 'MEOfficer', 'Trainee', 'ExpertApprover')),
    program_id uuid,
    cohort_id uuid,
    group_id uuid,
    validity tstzrange NOT NULL CHECK (NOT isempty(validity) AND NOT lower_inf(validity)
                                      AND lower_inc(validity) AND NOT upper_inc(validity)),
    revoked_at timestamptz,
    requested_by uuid NOT NULL,
    approved_by uuid NOT NULL,
    audit_ref uuid NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, id, user_id),
    FOREIGN KEY (tenant_id, user_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, approved_by) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id) REFERENCES core.cohort (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id)
        REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id),
    CHECK (cohort_id IS NULL OR program_id IS NOT NULL),
    CHECK (group_id IS NULL OR cohort_id IS NOT NULL),
    CHECK (approved_by <> requested_by AND approved_by <> user_id)
);

CREATE TABLE core.session (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    role_assignment_id uuid NOT NULL,
    token_sha256 bytea NOT NULL UNIQUE CHECK (octet_length(token_sha256) = 32),
    csrf_sha256 bytea NOT NULL CHECK (octet_length(csrf_sha256) = 32),
    auth_epoch bigint NOT NULL CHECK (auth_epoch > 0),
    idle_expires_at timestamptz NOT NULL,
    absolute_expires_at timestamptz NOT NULL CHECK (absolute_expires_at >= idle_expires_at),
    step_up_expires_at timestamptz,
    revoked_at timestamptz,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, user_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, role_assignment_id, user_id) REFERENCES gov.role_assignment (tenant_id, id, user_id)
);

CREATE TABLE gov.scoped_grant (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    subject_user_id uuid NOT NULL,
    grant_type text NOT NULL CHECK (grant_type IN ('teaching_minimal', 'individual_quality', 'approval_review',
        'tm_individual_exception', 'delegated_review', 'aggregate_export', 'sensitive_role')),
    program_id uuid NOT NULL,
    cohort_id uuid,
    group_id uuid,
    resource text NOT NULL CHECK (resource ~ '^R[0-9]{2}$'),
    purpose_code text NOT NULL CHECK (purpose_code ~ '^[A-Z][A-Z_]{0,63}$'),
    validity tstzrange NOT NULL CHECK (NOT isempty(validity) AND NOT lower_inf(validity)
                                      AND lower_inc(validity) AND NOT upper_inf(validity) AND NOT upper_inc(validity)),
    revoked_at timestamptz,
    requested_by uuid NOT NULL,
    approved_by uuid NOT NULL,
    reason_ref uuid NOT NULL,
    audit_ref uuid NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, subject_user_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, approved_by) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id) REFERENCES core.cohort (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id)
        REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id),
    CHECK (group_id IS NULL OR cohort_id IS NOT NULL),
    CHECK (approved_by <> requested_by AND approved_by <> subject_user_id)
);

CREATE TABLE core.staff_assignment (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    user_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid,
    duty text NOT NULL CHECK (duty IN ('manager', 'trainer', 'me', 'reviewer', 'assessor')),
    validity tstzrange NOT NULL CHECK (NOT isempty(validity) AND NOT lower_inf(validity)
                                      AND lower_inc(validity) AND NOT upper_inc(validity)),
    revoked_at timestamptz,
    revocation_reason text CHECK (revocation_reason ~ '^[A-Za-z0-9_.-]{1,80}$'),
    revocation_note text CHECK (char_length(revocation_note) BETWEEN 1 AND 1000),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, user_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id) REFERENCES core.cohort (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id)
        REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id),
    CHECK (group_id IS NULL OR duty IN ('manager', 'trainer', 'me')),
    CHECK ((revoked_at IS NULL) = (revocation_reason IS NULL)),
    CHECK (revocation_note IS NULL OR revoked_at IS NOT NULL),
    EXCLUDE USING gist (tenant_id WITH =, user_id WITH =, cohort_id WITH =, duty WITH =, validity WITH &&)
        WHERE (revoked_at IS NULL AND group_id IS NULL),
    EXCLUDE USING gist (tenant_id WITH =, user_id WITH =, group_id WITH =, duty WITH =, validity WITH &&)
        WHERE (revoked_at IS NULL AND group_id IS NOT NULL)
);
CREATE INDEX staff_assignment_subject ON core.staff_assignment (tenant_id, user_id);

-- One transaction lock per tenant. Readers lock before reading authority
-- or touching domain rows. Trusted authority writers lock before DML. The
-- trigger also covers direct maintenance DML, including changes to grants.
CREATE TABLE int001_private.authority_fence (
    tenant_id uuid PRIMARY KEY REFERENCES core.tenant (id) ON DELETE CASCADE
);
ALTER TABLE int001_private.authority_fence ENABLE ROW LEVEL SECURITY;
ALTER TABLE int001_private.authority_fence FORCE ROW LEVEL SECURITY;
CREATE POLICY authority_fence_owner ON int001_private.authority_fence TO qisha_f05_03_owner
    USING (true) WITH CHECK (true);
CREATE POLICY tenant_fence_seed ON core.tenant FOR SELECT TO qisha_f05_03_owner USING (true);
INSERT INTO int001_private.authority_fence SELECT id FROM core.tenant;

CREATE FUNCTION int001_private.initialize_authority_fence() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO int001_private.authority_fence (tenant_id) VALUES (NEW.id);
    RETURN NEW;
END;
$$;
CREATE TRIGGER initialize_authority_fence AFTER INSERT ON core.tenant
    FOR EACH ROW EXECUTE FUNCTION int001_private.initialize_authority_fence();

CREATE FUNCTION int001_private.fence_authority_write() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE tenant uuid;
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'Authority tenant cannot change' USING ERRCODE = '23514';
    END IF;
    tenant := CASE WHEN TG_OP = 'DELETE' THEN OLD.tenant_id ELSE NEW.tenant_id END;
    PERFORM 1 FROM int001_private.authority_fence WHERE tenant_id = tenant FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Authority fence is unavailable' USING ERRCODE = '23503';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER int001_tenant_proof_fence BEFORE INSERT OR UPDATE OR DELETE ON f05_03_private.session_grant
    FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write();

DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY['core.cohort_group', 'core.user_account', 'core.session',
        'gov.role_assignment', 'gov.scoped_grant', 'core.staff_assignment']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY authority_owner ON %s TO qisha_f05_03_owner USING (true) WITH CHECK (true)', relation);
        EXECUTE format('CREATE TRIGGER authority_fence BEFORE INSERT OR UPDATE OR DELETE ON %s '
            'FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write()', relation);
    END LOOP;
END;
$$;

-- Bind a tenant through the existing F05-03 mechanism before calling this
-- M01-facing entry point. The tenant proof alone cannot select an actor.
CREATE FUNCTION int001_private.lock_session(session_proof text, for_write boolean, csrf_proof text)
RETURNS TABLE (tenant_id uuid, user_id uuid, session_id uuid, auth_epoch bigint, active_role text,
               program_id uuid, cohort_id uuid, group_id uuid, fresh_step_up boolean, csrf_valid boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
DECLARE checked_at timestamptz;
BEGIN
    IF tenant IS NULL OR session_proof IS NULL OR char_length(session_proof) NOT BETWEEN 1 AND 256
       OR current_setting('transaction_isolation') <> 'read committed' THEN
        RETURN;
    END IF;
    IF for_write THEN
        PERFORM 1 FROM int001_private.authority_fence AS f WHERE f.tenant_id = tenant FOR UPDATE;
    ELSE
        PERFORM 1 FROM int001_private.authority_fence AS f WHERE f.tenant_id = tenant FOR SHARE;
    END IF;
    IF NOT FOUND OR app.current_tenant() IS DISTINCT FROM tenant THEN
        RETURN;
    END IF;
    checked_at := clock_timestamp();
    RETURN QUERY
        SELECT s.tenant_id, s.user_id, s.id, s.auth_epoch, r.role,
               r.program_id, r.cohort_id, r.group_id,
               coalesce(s.step_up_expires_at > checked_at, false),
               CASE WHEN char_length(csrf_proof) BETWEEN 1 AND 256
                    THEN s.csrf_sha256 = sha256(convert_to(csrf_proof, 'UTF8')) ELSE false END
        FROM core.session AS s
        JOIN core.user_account AS u ON (u.tenant_id, u.id) = (s.tenant_id, s.user_id)
        JOIN gov.role_assignment AS r ON (r.tenant_id, r.id, r.user_id) = (s.tenant_id, s.role_assignment_id, s.user_id)
        WHERE s.tenant_id = tenant AND s.token_sha256 = sha256(convert_to(session_proof, 'UTF8'))
          AND s.revoked_at IS NULL AND u.active AND u.auth_epoch = s.auth_epoch
          AND s.idle_expires_at > checked_at AND s.absolute_expires_at > checked_at
          AND r.revoked_at IS NULL AND r.validity @> checked_at;
END;
$$;

CREATE FUNCTION app.lock_int001_session(session_proof text)
RETURNS TABLE (tenant_id uuid, user_id uuid, session_id uuid, auth_epoch bigint, active_role text,
               program_id uuid, cohort_id uuid, group_id uuid, fresh_step_up boolean)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT tenant_id, user_id, session_id, auth_epoch, active_role, program_id, cohort_id, group_id, fresh_step_up
    FROM int001_private.lock_session(session_proof, false, NULL);
$$;
REVOKE ALL ON FUNCTION app.lock_int001_session(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.lock_int001_session(text) TO qisha_app;

CREATE FUNCTION app.int001_csrf_valid(session_proof text, csrf_proof text) RETURNS boolean
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT coalesce((SELECT csrf_valid FROM int001_private.lock_session(session_proof, false, csrf_proof)), false);
$$;
REVOKE ALL ON FUNCTION app.int001_csrf_valid(text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_csrf_valid(text, text) TO qisha_app;

-- M03 exposes only facts for the current authenticated subject. M02 still
-- evaluates the duty, current role, exact scope and action for the resource.
CREATE FUNCTION app.int001_staff_assignments(session_proof text)
RETURNS TABLE (tenant_id uuid, user_id uuid, program_id uuid, cohort_id uuid, duty text,
               valid_from timestamptz, valid_until timestamptz, revoked_at timestamptz, group_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(session_proof);
    IF NOT FOUND THEN
        RETURN;
    END IF;
    checked_at := clock_timestamp();
    RETURN QUERY
        SELECT a.tenant_id, a.user_id, a.program_id, a.cohort_id, a.duty,
               lower(a.validity), upper(a.validity), a.revoked_at, a.group_id
        FROM core.staff_assignment AS a
        WHERE (a.tenant_id, a.user_id) = (actor.tenant_id, actor.user_id)
          AND a.validity @> checked_at AND a.revoked_at IS NULL
        ORDER BY a.id;
END;
$$;
REVOKE ALL ON FUNCTION app.int001_staff_assignments(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_staff_assignments(text) TO qisha_app;
RESET ROLE;
