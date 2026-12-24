-- S1-BL-002 R-01..R-07 on the disposable F05-03 L2 cluster.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use the disposable F05-03 loopback database';
    END IF;
END;
$$;

SET ROLE qisha_f05_03_owner;

CREATE TABLE core.trainee_in_program (
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL,
    id uuid NOT NULL,
    pseudo_id text NOT NULL CHECK (pseudo_id ~ '^L2-PSEUDO-[A-Za-z0-9_-]{1,48}$'),
    PRIMARY KEY (tenant_id, program_id, id),
    UNIQUE (tenant_id, program_id, pseudo_id),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program(tenant_id, id)
);

CREATE TABLE core.roster_version (
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid NOT NULL,
    id uuid NOT NULL,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    frozen_at timestamptz,
    frozen_by uuid,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, group_id),
    UNIQUE (tenant_id, group_id, id),
    UNIQUE (tenant_id, program_id, id),
    CHECK ((frozen_at IS NULL) = (frozen_by IS NULL)),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id)
        REFERENCES core.cohort_group(tenant_id, program_id, cohort_id, id)
);

CREATE TABLE core.roster_membership (
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL,
    roster_id uuid NOT NULL,
    id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    eligible boolean NOT NULL,
    PRIMARY KEY (tenant_id, roster_id, id),
    UNIQUE (tenant_id, roster_id, trainee_id),
    FOREIGN KEY (tenant_id, program_id, roster_id) REFERENCES core.roster_version(tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, program_id, trainee_id) REFERENCES core.trainee_in_program(tenant_id, program_id, id)
);

CREATE TABLE core.roster_replay (
    tenant_id uuid NOT NULL,
    group_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    auth_epoch integer NOT NULL CHECK (auth_epoch > 0),
    key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
    roster_id uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, group_id, actor_id, auth_epoch, key_digest),
    FOREIGN KEY (tenant_id, group_id, roster_id) REFERENCES core.roster_version(tenant_id, group_id, id)
);

CREATE TABLE audit.roster_event (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL UNIQUE,
    stream text NOT NULL CHECK (stream IN ('success', 'denial')),
    seq bigint NOT NULL CHECK (seq > 0),
    content text NOT NULL,
    detail text NOT NULL,
    prev_hash text NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
    event_hash text NOT NULL CHECK (event_hash ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (tenant_id, stream, seq)
);

CREATE FUNCTION app.guard_roster_membership() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE tenant uuid; roster uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN
        tenant := OLD.tenant_id;
        roster := OLD.roster_id;
    ELSE
        tenant := NEW.tenant_id;
        roster := NEW.roster_id;
    END IF;
    PERFORM 1 FROM core.roster_version
        WHERE (tenant_id, id) = (tenant, roster) AND frozen_at IS NULL FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Roster is not a draft' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER roster_membership_draft BEFORE INSERT OR UPDATE OR DELETE ON core.roster_membership
    FOR EACH ROW EXECUTE FUNCTION app.guard_roster_membership();

CREATE FUNCTION app.guard_roster_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.version <> 1 OR NEW.frozen_at IS NOT NULL THEN
            RAISE EXCEPTION 'Roster must begin as a draft' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.frozen_at IS NOT NULL OR NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'Invalid roster transition' USING ERRCODE = '23514';
    END IF;
    IF NEW.frozen_at IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM core.roster_membership
        WHERE (tenant_id, roster_id) = (NEW.tenant_id, NEW.id) AND eligible
    ) THEN
        RAISE EXCEPTION 'Roster has no eligible members' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER roster_version_draft BEFORE INSERT OR UPDATE ON core.roster_version
    FOR EACH ROW EXECUTE FUNCTION app.guard_roster_version();

CREATE TRIGGER roster_audit_immutable BEFORE UPDATE OR DELETE ON audit.roster_event
    FOR EACH ROW EXECUTE FUNCTION app.reject_program_audit_change();

DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'core.trainee_in_program'::regclass,
        'core.roster_version'::regclass, 'core.roster_membership'::regclass,
        'core.roster_replay'::regclass, 'audit.roster_event'::regclass
    ] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY roster_tenant ON %s TO qisha_app
                       USING (tenant_id = app.current_tenant())
                       WITH CHECK (tenant_id = app.current_tenant())', relation);
    END LOOP;
END;
$$;

-- Project only the requested roster scope. The application keeps no direct
-- privilege on the canonical group table.
CREATE FUNCTION app.roster_group_scope(target_tenant uuid, target_group uuid)
RETURNS TABLE (program_id uuid, cohort_id uuid, group_id uuid)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT g.program_id, g.cohort_id, g.id
    FROM core.cohort_group AS g
    WHERE (g.tenant_id, g.id) = (target_tenant, target_group)
      AND g.tenant_id = app.current_tenant();
$$;
REVOKE ALL ON FUNCTION app.roster_group_scope(uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.roster_group_scope(uuid, uuid) TO qisha_app;

GRANT SELECT ON core.trainee_in_program, core.roster_version,
    core.roster_membership, core.roster_replay, audit.roster_event TO qisha_app;
GRANT INSERT ON core.roster_version, core.roster_membership, core.roster_replay, audit.roster_event TO qisha_app;
GRANT UPDATE (version, frozen_at, frozen_by) ON core.roster_version TO qisha_app;
GRANT UPDATE (eligible), DELETE ON core.roster_membership TO qisha_app;
RESET ROLE;
