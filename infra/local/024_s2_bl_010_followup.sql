-- Private S2-BL-010 storage for the guarded disposable profile.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

-- Each corrective action has one immutable indicator and follow-up window
-- under migration 023. Refer to that record instead of storing a second copy.
CREATE TABLE decision.follow_up (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    action_id uuid NOT NULL,
    baseline_run_id uuid NOT NULL,
    declared_by uuid NOT NULL,
    declared_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, action_id),
    FOREIGN KEY (tenant_id, action_id) REFERENCES decision.corrective_action,
    FOREIGN KEY (tenant_id, baseline_run_id) REFERENCES measure.calculation_run,
    FOREIGN KEY (tenant_id, declared_by) REFERENCES core.user_account
);

-- An outcome is an immutable historical observation. Current validity must
-- be resolved from M06 status and current action/review dependencies on read.
CREATE TABLE decision.follow_up_outcome (
    tenant_id uuid NOT NULL,
    follow_up_id uuid NOT NULL,
    outcome_run_id uuid,
    absence_reason_code text CHECK (length(btrim(absence_reason_code)) > 0),
    label text NOT NULL,
    recorded_by uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (tenant_id, follow_up_id),
    FOREIGN KEY (tenant_id, follow_up_id) REFERENCES decision.follow_up,
    FOREIGN KEY (tenant_id, outcome_run_id) REFERENCES measure.calculation_run,
    FOREIGN KEY (tenant_id, recorded_by) REFERENCES core.user_account,
    CHECK (
        (label IN ('descriptive', 'inconclusive') AND outcome_run_id IS NOT NULL AND absence_reason_code IS NULL)
        OR (label = 'no_data' AND outcome_run_id IS NULL AND absence_reason_code IS NOT NULL)
    )
);

CREATE TABLE decision.decision_loop_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    review_cycle integer NOT NULL,
    effective_version bigint NOT NULL CHECK (effective_version > 0),
    event text NOT NULL CHECK (event IN ('close', 'reopen')),
    reason_code text NOT NULL CHECK (length(btrim(reason_code)) > 0),
    recorded_by uuid NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id, review_cycle) REFERENCES decision.review_cycle,
    FOREIGN KEY (tenant_id, recorded_by) REFERENCES core.user_account
);

-- Keep the tables inert until canonical transaction composition binds
-- current authority, exact action/run scope, evidence and M12 audit.
-- A loop event has no effect on the accepted recommendation state machine.
CREATE FUNCTION decision.reject_unbound_follow_up() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Authoritative follow-up command unavailable' USING ERRCODE = '42501';
END $$;
REVOKE ALL ON FUNCTION decision.reject_unbound_follow_up() FROM PUBLIC, qisha_app;

DO $$
DECLARE
    table_name text;
BEGIN
    FOREACH table_name IN ARRAY ARRAY['follow_up', 'follow_up_outcome', 'decision_loop_event'] LOOP
        EXECUTE format('ALTER TABLE decision.%I ENABLE ROW LEVEL SECURITY', table_name);
        EXECUTE format('ALTER TABLE decision.%I FORCE ROW LEVEL SECURITY', table_name);
        EXECUTE format(
            'CREATE POLICY owner_scope ON decision.%I TO qisha_f05_03_owner
             USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())',
            table_name
        );
        EXECUTE format('REVOKE ALL ON TABLE decision.%I FROM PUBLIC, qisha_app', table_name);
        EXECUTE format(
            'CREATE TRIGGER command_required BEFORE INSERT ON decision.%I
             FOR EACH ROW EXECUTE FUNCTION decision.reject_unbound_follow_up()', table_name
        );
        EXECUTE format(
            'CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON decision.%I
             FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change()', table_name
        );
    END LOOP;
END $$;

RESET ROLE;
