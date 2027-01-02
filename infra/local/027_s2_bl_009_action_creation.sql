-- Guarded C-11 creation for the disposable profile.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

CREATE TABLE decision.corrective_action_command (
    tenant_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    idempotency_key text NOT NULL CHECK (idempotency_key ~ '^[!-~]{1,255}$'),
    request_sha256 text NOT NULL CHECK (request_sha256 ~ '^[a-f0-9]{64}$'),
    action_id uuid NOT NULL,
    review_id uuid NOT NULL,
    basis text CHECK (length(basis) <= 1000),
    overdue_on_create boolean NOT NULL,
    audit_event_id text NOT NULL,
    PRIMARY KEY (tenant_id, action_id),
    UNIQUE (tenant_id, actor_id, idempotency_key),
    UNIQUE (tenant_id, audit_event_id),
    FOREIGN KEY (tenant_id, action_id) REFERENCES decision.corrective_action
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (tenant_id, review_id) REFERENCES decision.review_publication,
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account,
    FOREIGN KEY (tenant_id, audit_event_id) REFERENCES audit.audit_event
);

ALTER TABLE decision.corrective_action_command ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.corrective_action_command FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON decision.corrective_action_command TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE TRIGGER corrective_action_command_immutable
    BEFORE UPDATE OR DELETE ON decision.corrective_action_command
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();
REVOKE ALL ON TABLE decision.corrective_action_command FROM PUBLIC, qisha_app;

-- The owner-only command writes the canonical audit and prepared command in
-- the same transaction before INSERT. The existing trigger still rejects
-- direct inserts and checks the exact published source under the same locks.
CREATE OR REPLACE FUNCTION decision.reject_unbound_corrective_action() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Corrective action requires read committed isolation' USING ERRCODE = '25000';
    END IF;
    PERFORM 1
    FROM decision.corrective_action_command command
    JOIN audit.audit_event event
      ON (command.tenant_id, command.audit_event_id) = (event.tenant_id, event.id)
    JOIN decision.review_publication published
      ON (command.tenant_id, command.review_id) = (published.tenant_id, published.review_id)
    JOIN decision.review review
      ON (published.tenant_id, published.review_id) = (review.tenant_id, review.id)
    JOIN decision.recommendation recommendation
      ON (published.tenant_id, published.recommendation_id) = (recommendation.tenant_id, recommendation.id)
    JOIN measure.calculation_run run
      ON (published.tenant_id, published.run_id) = (run.tenant_id, run.id)
    WHERE (command.tenant_id, command.action_id, command.review_id)
        = (NEW.tenant_id, NEW.id, NEW.review_id)
      AND (event.event_type, event.actor_id, event.actor_role, event.resource_type,
           event.resource_id, event.action, event.outcome, event.reference)
        = ('action.created', command.actor_id::text, 'TrainingManager', 'R18',
           NEW.id::text, 'C', 'succeeded', NEW.id::text)
      AND review.decision IN ('accept', 'modify')
      AND (published.recommendation_id, published.review_cycle, published.effective_version,
           published.draft_sha256, published.evidence_link_id, published.run_id)
        IS NOT DISTINCT FROM (NEW.recommendation_id, NEW.review_cycle, NEW.effective_version,
                              NEW.draft_sha256, NEW.evidence_link_id, NEW.run_id)
      AND (run.program_id, run.cohort_id, run.group_id) = (NEW.program_id, NEW.cohort_id, NEW.group_id)
      AND (recommendation.program_id, recommendation.cohort_id) = (NEW.program_id, NEW.cohort_id)
    FOR UPDATE OF recommendation, run;
    IF NOT FOUND OR EXISTS (
        SELECT 1 FROM decision.review_cycle later
        WHERE (later.tenant_id, later.recommendation_id) = (NEW.tenant_id, NEW.recommendation_id)
          AND later.cycle > NEW.review_cycle
    ) OR EXISTS (
        SELECT 1 FROM measure.result_status_event state
        WHERE (state.tenant_id, state.run_id) = (NEW.tenant_id, NEW.run_id)
    ) THEN
        RAISE EXCEPTION 'Authoritative current corrective-action decision unavailable'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;

REVOKE ALL ON FUNCTION decision.reject_unbound_corrective_action() FROM PUBLIC, qisha_app;
RESET ROLE;
