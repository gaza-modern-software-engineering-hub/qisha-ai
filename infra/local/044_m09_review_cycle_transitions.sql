-- Guarded C-10 loop events and the review cycles they open, for the disposable profile.
-- Requires 020, 021, 024 and 026. Earlier cycles and decisions stay unchanged.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

ALTER TABLE decision.review_cycle DROP CONSTRAINT review_cycle_cycle_check;
ALTER TABLE decision.review_cycle ADD CONSTRAINT review_cycle_cycle_check CHECK (cycle > 0);
ALTER TABLE decision.review_coordination_command
    DROP CONSTRAINT review_coordination_command_request_version_check;
ALTER TABLE decision.review_coordination_command
    ADD CONSTRAINT review_coordination_command_request_version_check
    CHECK (request_version ~ '^"[1-9][0-9]*:[1-9][0-9]*:[0-9]+"$'
           AND split_part(request_version, ':', 2) = cycle::text);

CREATE TABLE decision.decision_loop_command (
    tenant_id uuid NOT NULL,
    loop_event_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    sequence bigint NOT NULL CHECK (sequence > 0),
    review_id uuid NOT NULL,
    actor_role text NOT NULL,
    person_id uuid NOT NULL,
    binding_id uuid NOT NULL,
    reason_note text CHECK (length(reason_note) <= 1000),
    audit_event_id text NOT NULL,
    PRIMARY KEY (tenant_id, loop_event_id),
    UNIQUE (tenant_id, recommendation_id, sequence),
    UNIQUE (tenant_id, audit_event_id),
    FOREIGN KEY (tenant_id, loop_event_id) REFERENCES decision.decision_loop_event DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (tenant_id, review_id) REFERENCES decision.review,
    FOREIGN KEY (tenant_id, binding_id) REFERENCES int001_private.identity_staff_binding_event (tenant_id, id),
    FOREIGN KEY (tenant_id, audit_event_id) REFERENCES audit.audit_event
);

-- Lineage of every cycle after the first: the reopening and the decision it reopened.
CREATE TABLE decision.review_cycle_opening (
    tenant_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    cycle integer NOT NULL CHECK (cycle > 1),
    loop_event_id uuid NOT NULL,
    previous_review_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, recommendation_id, cycle),
    UNIQUE (tenant_id, loop_event_id),
    FOREIGN KEY (tenant_id, recommendation_id, cycle) REFERENCES decision.review_cycle
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (tenant_id, loop_event_id) REFERENCES decision.decision_loop_event,
    FOREIGN KEY (tenant_id, previous_review_id) REFERENCES decision.review
);

CREATE FUNCTION decision.guard_loop_event() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE previous record;
BEGIN
    PERFORM 1 FROM decision.recommendation r
    WHERE (r.tenant_id, r.id) = (NEW.tenant_id, NEW.recommendation_id) FOR UPDATE;
    SELECT command.sequence, event.event INTO previous
    FROM decision.decision_loop_command command
    JOIN decision.decision_loop_event event
      ON (event.tenant_id, event.id) = (command.tenant_id, command.loop_event_id)
    WHERE (command.tenant_id, command.recommendation_id) = (NEW.tenant_id, NEW.recommendation_id)
    ORDER BY command.sequence DESC LIMIT 1;
    IF NOT EXISTS (
        SELECT 1 FROM decision.decision_loop_command command
        JOIN audit.audit_event event ON (event.tenant_id, event.id) = (command.tenant_id, command.audit_event_id)
        JOIN decision.review_cycle cycle ON (cycle.tenant_id, cycle.recommendation_id, cycle.cycle, cycle.effective_version)
            = (NEW.tenant_id, NEW.recommendation_id, NEW.review_cycle, NEW.effective_version)
        JOIN decision.review review ON (review.tenant_id, review.id, review.recommendation_id, review.review_cycle)
            = (command.tenant_id, command.review_id, NEW.recommendation_id, NEW.review_cycle)
        WHERE (command.tenant_id, command.loop_event_id, command.recommendation_id)
            = (NEW.tenant_id, NEW.id, NEW.recommendation_id)
          AND command.sequence = coalesce(previous.sequence, 0) + 1
          AND (event.event_type, event.actor_id, event.actor_role, event.resource_type, event.resource_id,
               event.action, event.outcome, event.reason_code, event.reference, event.occurred_at)
            = (CASE NEW.event WHEN 'close' THEN 'loop.closed' ELSE 'loop.reopened' END, NEW.recorded_by::text,
               command.actor_role, 'R17', NEW.recommendation_id, 'A', 'succeeded', NEW.reason_code,
               NEW.id::text, NEW.recorded_at)
          AND NOT EXISTS (
              SELECT 1 FROM decision.review_cycle later
              WHERE (later.tenant_id, later.recommendation_id) = (cycle.tenant_id, cycle.recommendation_id)
                AND later.cycle > cycle.cycle)
    ) THEN
        RAISE EXCEPTION 'Authoritative follow-up command unavailable' USING ERRCODE = '42501';
    ELSIF (NEW.event = 'reopen') IS DISTINCT FROM (coalesce(previous.event, 'reopen') = 'close') THEN
        RAISE EXCEPTION 'The decision loop is not in the required state' USING ERRCODE = '23514';
    ELSIF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Loop events require read committed isolation' USING ERRCODE = '25000';
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION decision.guard_review_cycle_opening() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.cycle > 1 AND NOT EXISTS (
        SELECT 1 FROM decision.review_cycle_opening opening
        JOIN decision.decision_loop_event event
          ON (event.tenant_id, event.id) = (opening.tenant_id, opening.loop_event_id)
        JOIN decision.review review ON (review.tenant_id, review.id) = (opening.tenant_id, opening.previous_review_id)
        WHERE (opening.tenant_id, opening.recommendation_id, opening.cycle)
            = (NEW.tenant_id, NEW.recommendation_id, NEW.cycle)
          AND (event.event, event.recommendation_id, event.review_cycle)
            = ('reopen', NEW.recommendation_id, NEW.cycle - 1)
          AND (review.recommendation_id, review.review_cycle) = (NEW.recommendation_id, NEW.cycle - 1)
    ) THEN
        RAISE EXCEPTION 'A later review cycle requires its authoritative reopening' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER command_required ON decision.decision_loop_event;
CREATE TRIGGER command_required BEFORE INSERT ON decision.decision_loop_event
    FOR EACH ROW EXECUTE FUNCTION decision.guard_loop_event();
CREATE TRIGGER review_cycle_opening_guard BEFORE INSERT ON decision.review_cycle
    FOR EACH ROW EXECUTE FUNCTION decision.guard_review_cycle_opening();

DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY['decision.decision_loop_command', 'decision.review_cycle_opening']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())', relation);
        EXECUTE format('REVOKE ALL ON TABLE %s FROM PUBLIC, qisha_app', relation);
        EXECUTE format('CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change()', relation);
    END LOOP;
END $$;
REVOKE ALL ON FUNCTION decision.guard_loop_event(), decision.guard_review_cycle_opening() FROM PUBLIC, qisha_app;
RESET ROLE;
