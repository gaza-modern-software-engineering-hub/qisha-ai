-- Local M12 event persistence for the guarded F05-03 coexistence profile.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

CREATE SCHEMA IF NOT EXISTS audit AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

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
    justification_ref uuid,
    versions text[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (tenant_id, id)
);

CREATE FUNCTION audit.reject_event_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'M12 audit events are append-only' USING ERRCODE = '42501';
END;
$$;
REVOKE ALL ON FUNCTION audit.reject_event_mutation() FROM PUBLIC;

CREATE TRIGGER audit_event_immutable
    BEFORE UPDATE OR DELETE ON audit.audit_event
    FOR EACH ROW EXECUTE FUNCTION audit.reject_event_mutation();

ALTER TABLE audit.audit_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.audit_event FORCE ROW LEVEL SECURITY;
CREATE POLICY audit_event_owner ON audit.audit_event TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
RESET ROLE;
