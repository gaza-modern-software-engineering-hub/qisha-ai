-- The first authenticated requester of each generated draft, for the disposable profile.
-- Requires 018. Earlier drafts have no row and must never be given one: nothing
-- recorded who requested them, so C-06 and C-11 cannot prove independence there.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

CREATE TABLE decision.recommendation_generation (
    tenant_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    run_id uuid NOT NULL,
    rule_id uuid NOT NULL,
    requested_by uuid NOT NULL,
    requested_at timestamptz NOT NULL,
    audit_event_id text NOT NULL,
    PRIMARY KEY (tenant_id, recommendation_id),
    UNIQUE (tenant_id, audit_event_id),
    FOREIGN KEY (tenant_id, recommendation_id) REFERENCES decision.recommendation,
    FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run,
    FOREIGN KEY (tenant_id, rule_id) REFERENCES decision.recommendation_rule_version,
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.user_account,
    FOREIGN KEY (tenant_id, audit_event_id) REFERENCES audit.audit_event
);
ALTER TABLE decision.recommendation_generation ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_generation FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON decision.recommendation_generation TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());

CREATE FUNCTION decision.guard_recommendation_generation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM decision.recommendation r
        JOIN audit.audit_event event ON (event.tenant_id, event.id) = (r.tenant_id, NEW.audit_event_id)
        WHERE (r.tenant_id, r.id, r.run_id, r.rule_id)
            = (NEW.tenant_id, NEW.recommendation_id, NEW.run_id, NEW.rule_id)
          AND (event.event_type, event.actor_id, event.actor_role, event.resource_type, event.resource_id,
               event.outcome, event.reference, event.occurred_at)
            = ('rec.generated', NEW.requested_by::text, 'MEOfficer', 'R16', NEW.recommendation_id,
               'succeeded', NEW.run_id::text, NEW.requested_at)
    ) OR EXISTS (
        -- Provenance belongs to the generation, so it cannot follow any later step.
        SELECT 1 FROM decision.review_cycle c
        WHERE (c.tenant_id, c.recommendation_id) = (NEW.tenant_id, NEW.recommendation_id)
    ) THEN
        RAISE EXCEPTION 'Generation provenance requires the exact draft and its audit' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER recommendation_generation_guard BEFORE INSERT ON decision.recommendation_generation
    FOR EACH ROW EXECUTE FUNCTION decision.guard_recommendation_generation();
CREATE TRIGGER recommendation_generation_immutable BEFORE UPDATE OR DELETE ON decision.recommendation_generation
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();
REVOKE ALL ON TABLE decision.recommendation_generation FROM PUBLIC, qisha_app;
REVOKE ALL ON FUNCTION decision.guard_recommendation_generation() FROM PUBLIC, qisha_app;
RESET ROLE;
