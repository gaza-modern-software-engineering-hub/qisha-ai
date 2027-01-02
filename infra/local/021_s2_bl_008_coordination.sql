-- Private, append-only coordination status history and principal-bound receipts.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

ALTER TABLE decision.escalation ADD CONSTRAINT escalation_coordination_scope
    UNIQUE (tenant_id, id, recommendation_id, cycle, raised_by);

CREATE TABLE decision.review_coordination_command (
    tenant_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    cycle integer NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    actor_id uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('API-C-05', 'API-C-07')),
    idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 255),
    request_version text NOT NULL CHECK (request_version ~ '^"[1-9][0-9]*:1:[0-9]+"$'),
    reviewer_id uuid,
    assignment_sequence bigint,
    escalation_id uuid,
    audit_event_id text NOT NULL,
    status text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, recommendation_id, cycle, revision),
    UNIQUE (tenant_id, actor_id, operation, idempotency_key),
    UNIQUE (tenant_id, recommendation_id, cycle, assignment_sequence),
    UNIQUE (tenant_id, escalation_id),
    UNIQUE (tenant_id, audit_event_id),
    FOREIGN KEY (tenant_id, recommendation_id, cycle) REFERENCES decision.review_cycle,
    FOREIGN KEY (tenant_id, recommendation_id, cycle, assignment_sequence, reviewer_id)
        REFERENCES decision.review_assignment (tenant_id, recommendation_id, cycle, sequence, reviewer_id),
    FOREIGN KEY (tenant_id, escalation_id, recommendation_id, cycle, actor_id)
        REFERENCES decision.escalation (tenant_id, id, recommendation_id, cycle, raised_by),
    FOREIGN KEY (tenant_id, audit_event_id) REFERENCES audit.audit_event (tenant_id, id),
    CHECK (
        (operation = 'API-C-05' AND status = 'pending_review' AND reviewer_id IS NOT NULL
            AND assignment_sequence IS NOT NULL AND escalation_id IS NULL)
        OR
        (operation = 'API-C-07' AND status = 'pending_reviewer' AND reviewer_id IS NULL
            AND assignment_sequence IS NULL AND escalation_id IS NOT NULL)
    )
);

ALTER TABLE decision.review_coordination_command ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.review_coordination_command FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON decision.review_coordination_command TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE TRIGGER review_coordination_command_immutable
    BEFORE UPDATE OR DELETE ON decision.review_coordination_command
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();
REVOKE ALL ON TABLE decision.review_coordination_command FROM PUBLIC, qisha_app;

-- C-04 remains append-only and applicable before coordination. Its immutable
-- base draft stays untouched, so the logical review status must be consulted
-- under the same recommendation lock used by both command adapters.
CREATE FUNCTION decision.guard_evidence_before_coordination() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Recommendation evidence requires read committed isolation'
            USING ERRCODE = '25000';
    END IF;
    PERFORM 1 FROM decision.recommendation r
    WHERE (r.tenant_id, r.id) = (NEW.tenant_id, NEW.recommendation_id)
    FOR UPDATE;
    IF EXISTS (
        SELECT 1 FROM decision.review_coordination_command c
        WHERE (c.tenant_id, c.recommendation_id) = (NEW.tenant_id, NEW.recommendation_id)
    ) THEN
        RAISE EXCEPTION 'Recommendation evidence must precede coordination'
            USING ERRCODE = '23514', CONSTRAINT = 'recommendation_evidence_before_coordination';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER recommendation_evidence_before_coordination
    BEFORE INSERT ON decision.recommendation_evidence
    FOR EACH ROW EXECUTE FUNCTION decision.guard_evidence_before_coordination();
REVOKE ALL ON FUNCTION decision.guard_evidence_before_coordination() FROM PUBLIC, qisha_app;

CREATE FUNCTION decision.guard_unassigned_review() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE latest_status text;
BEGIN
    PERFORM 1 FROM decision.recommendation r
    WHERE (r.tenant_id, r.id) = (NEW.tenant_id, NEW.recommendation_id)
    FOR UPDATE;
    SELECT c.status INTO latest_status FROM decision.review_coordination_command c
    WHERE (c.tenant_id, c.recommendation_id, c.cycle) =
        (NEW.tenant_id, NEW.recommendation_id, NEW.review_cycle)
    ORDER BY c.revision DESC LIMIT 1;
    IF latest_status = 'pending_reviewer' THEN
        RAISE EXCEPTION 'A recommendation awaiting an assignment cannot be reviewed' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER review_current_coordination_guard BEFORE INSERT ON decision.review
    FOR EACH ROW EXECUTE FUNCTION decision.guard_unassigned_review();
REVOKE ALL ON FUNCTION decision.guard_unassigned_review() FROM PUBLIC, qisha_app;
RESET ROLE;
