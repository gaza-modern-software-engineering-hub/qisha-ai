-- Private S2-BL-009 storage for the guarded disposable profile.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

CREATE TABLE decision.corrective_action (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    review_id uuid NOT NULL,
    review_cycle integer NOT NULL CHECK (review_cycle > 0),
    effective_version bigint NOT NULL CHECK (effective_version > 0),
    draft_sha256 text NOT NULL CHECK (draft_sha256 ~ '^[a-f0-9]{64}$'),
    evidence_link_id uuid,
    run_id uuid NOT NULL,
    owner_id uuid NOT NULL,
    due_date date NOT NULL CHECK (isfinite(due_date)),
    metric_code text NOT NULL CHECK (length(btrim(metric_code)) > 0),
    instrument_version text NOT NULL CHECK (length(btrim(instrument_version)) > 0),
    skill_version text CHECK (length(btrim(skill_version)) > 0),
    target_version text CHECK (length(btrim(target_version)) > 0),
    follow_up_start date NOT NULL CHECK (isfinite(follow_up_start)),
    follow_up_end date NOT NULL CHECK (isfinite(follow_up_end) AND follow_up_end >= follow_up_start),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id)
        REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id),
    FOREIGN KEY (tenant_id, recommendation_id, review_cycle) REFERENCES decision.review_cycle,
    FOREIGN KEY (tenant_id, review_id) REFERENCES decision.review,
    FOREIGN KEY (tenant_id, owner_id) REFERENCES core.user_account,
    FOREIGN KEY (tenant_id, evidence_link_id) REFERENCES decision.recommendation_evidence (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run
);

ALTER TABLE decision.corrective_action ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.corrective_action FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON decision.corrective_action TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
REVOKE ALL ON TABLE decision.corrective_action FROM PUBLIC, qisha_app;

-- Review history stores the reviewed snapshot. It does not establish a
-- published current decision or the current independence of its reviewer.
-- Enable creation only through a later guarded command that establishes
-- those facts and binds the exact source, scope, owner, indicator and M12 audit.
CREATE FUNCTION decision.reject_unbound_corrective_action() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Authoritative current corrective-action decision unavailable'
        USING ERRCODE = '42501';
END $$;
CREATE TRIGGER corrective_action_insert_guard
    BEFORE INSERT ON decision.corrective_action
    FOR EACH ROW EXECUTE FUNCTION decision.reject_unbound_corrective_action();
CREATE TRIGGER corrective_action_source_immutable
    BEFORE UPDATE OR DELETE ON decision.corrective_action
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();
REVOKE ALL ON FUNCTION decision.reject_unbound_corrective_action() FROM PUBLIC, qisha_app;

RESET ROLE;