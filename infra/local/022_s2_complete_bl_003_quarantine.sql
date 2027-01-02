-- S2-COMPLETE-BL-003: guarded quarantine escalation in the disposable L2 profile.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
        OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
        OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

CREATE TABLE "import".quarantine_escalation (
    tenant_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    case_id uuid NOT NULL,
    case_version bigint NOT NULL CHECK (case_version > 1),
    id uuid NOT NULL,
    actor_id uuid NOT NULL,
    reason_code text NOT NULL CHECK (reason_code = 'further_independent_review_needed'),
    reason_note text CHECK (char_length(reason_note) BETWEEN 1 AND 1000),
    occurred_at timestamptz NOT NULL,
    replay_key uuid,
    audit_id text NOT NULL,
    PRIMARY KEY (tenant_id, case_id),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, actor_id, replay_key),
    UNIQUE (tenant_id, audit_id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, batch_id)
        REFERENCES "import".import_batch (tenant_id, program_id, cohort_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, audit_id) REFERENCES audit.audit_event (tenant_id, id)
);
-- Validation can replace its pre-commit case projection. Keep its recorded
-- escalation tied to the original case ID and generation in private history.
ALTER TABLE "import".quarantine_escalation ENABLE ROW LEVEL SECURITY;
ALTER TABLE "import".quarantine_escalation FORCE ROW LEVEL SECURITY;
CREATE POLICY escalation_history_owner ON "import".quarantine_escalation
    TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
REVOKE ALL ON "import".quarantine_escalation FROM PUBLIC, qisha_app, qisha_worker;

CREATE FUNCTION "import".reject_escalation_history_mutation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Quarantine escalation history is append-only' USING ERRCODE = '42501';
END $$;
REVOKE ALL ON FUNCTION "import".reject_escalation_history_mutation() FROM PUBLIC;
CREATE TRIGGER escalation_immutable BEFORE UPDATE OR DELETE ON "import".quarantine_escalation
    FOR EACH ROW EXECUTE FUNCTION "import".reject_escalation_history_mutation();

CREATE POLICY escalation_batch_owner ON "import".import_batch FOR SELECT
    TO qisha_f05_03_owner USING (session_user = 'qisha_app' AND tenant_id = app.current_tenant());
-- Match the worker's batch-before-case row lock order. This policy allows
-- locking the batch while prohibiting updates through this path.
CREATE POLICY escalation_batch_owner_lock ON "import".import_batch FOR UPDATE
    TO qisha_f05_03_owner USING (session_user = 'qisha_app' AND tenant_id = app.current_tenant())
    WITH CHECK (false);
CREATE POLICY escalation_case_owner_read ON "import".quarantine_case FOR SELECT
    TO qisha_f05_03_owner USING (tenant_id = app.current_tenant());
CREATE POLICY escalation_case_owner_update ON "import".quarantine_case FOR UPDATE
    TO qisha_f05_03_owner USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());

CREATE FUNCTION app.quarantine_escalate(
    p_proof text, p_csrf text, p_program uuid, p_cohort uuid, p_case uuid,
    p_version bigint, p_reason text, p_note text, p_key uuid
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    actor record;
    current_case record;
    locked_batch uuid;
    previous "import".quarantine_escalation%ROWTYPE;
    escalation_id uuid;
    audit_id text;
    occurred timestamptz;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(p_proof, false, p_csrf);
    IF NOT FOUND THEN
        RETURN jsonb_build_object('code', 'unauthenticated');
    END IF;
    IF actor.csrf_valid IS NOT TRUE THEN
        RETURN jsonb_build_object('code', 'csrf_rejected');
    END IF;
    IF actor.active_role <> 'MEOfficer' OR actor.fresh_step_up IS NOT TRUE THEN
        RETURN jsonb_build_object('code', 'forbidden');
    END IF;
    -- R11 escalation uses the cohort ME assignment, as does the existing R11
    -- case reader. A group-limited session cannot acquire cohort authority.
    IF actor.group_id IS NOT NULL
        OR (actor.program_id IS NOT NULL AND actor.program_id IS DISTINCT FROM p_program)
        OR (actor.cohort_id IS NOT NULL AND actor.cohort_id IS DISTINCT FROM p_cohort)
        OR NOT EXISTS (
            SELECT FROM app.int001_staff_assignments(p_proof) a
            WHERE (a.tenant_id, a.user_id, a.program_id, a.cohort_id)
                = (actor.tenant_id, actor.user_id, p_program, p_cohort)
                AND a.duty = 'me' AND a.group_id IS NULL
        ) THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;

    IF p_key IS NOT NULL THEN
        PERFORM pg_advisory_xact_lock(hashtextextended(
            concat_ws(':', 'quarantine-escalate', actor.tenant_id, actor.user_id, p_key), 22));
    END IF;

    SELECT b.id INTO locked_batch
    FROM "import".quarantine_case c
    JOIN "import".import_batch b
        ON (b.tenant_id, b.id) = (c.tenant_id, c.batch_id)
    WHERE c.tenant_id = actor.tenant_id AND c.id = p_case
        AND (b.program_id, b.cohort_id) = (p_program, p_cohort)
        AND b.state IN ('validated', 'commit_pending', 'committed', 'commit_failed')
    FOR SHARE OF b;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;
    SELECT c.state, c.version, c.batch_id INTO current_case
    FROM "import".quarantine_case c
    WHERE c.tenant_id = actor.tenant_id AND c.id = p_case AND c.batch_id = locked_batch
    FOR UPDATE;
    IF NOT FOUND THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;
    -- Recheck time-sensitive authority after any lock wait.
    IF NOT EXISTS (
        SELECT FROM app.lock_int001_session(p_proof) s
        JOIN app.int001_staff_assignments(p_proof) a USING (tenant_id, user_id)
        WHERE s.fresh_step_up AND a.program_id = p_program AND a.cohort_id = p_cohort
            AND a.duty = 'me' AND a.group_id IS NULL
    ) THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;
    IF p_version IS NULL OR p_version < 1
        OR p_reason IS DISTINCT FROM 'further_independent_review_needed'
        OR (p_note IS NOT NULL AND (char_length(p_note) NOT BETWEEN 1 AND 1000
            OR p_note ~ '[[:cntrl:]]' OR btrim(p_note) = '')) THEN
        RETURN jsonb_build_object('code', 'invalid_request');
    END IF;

    IF p_key IS NOT NULL THEN
        SELECT * INTO previous FROM "import".quarantine_escalation e
        WHERE (e.tenant_id, e.actor_id, e.replay_key) = (actor.tenant_id, actor.user_id, p_key);
        IF FOUND THEN
            IF previous.occurred_at + interval '5 minutes' <= clock_timestamp()
                OR (previous.case_id, previous.case_version - 1, previous.reason_code, previous.reason_note)
                IS DISTINCT FROM (p_case, p_version, p_reason, p_note) THEN
                RETURN jsonb_build_object('code', 'idempotency_conflict');
            END IF;
            IF (current_case.state, current_case.version)
                IS DISTINCT FROM ('escalated'::text, previous.case_version) THEN
                RETURN jsonb_build_object('code', 'version_conflict');
            END IF;
            RETURN jsonb_build_object('id', p_case, 'state', 'escalated',
                                      'version', previous.case_version, 'replayed', true);
        END IF;
    END IF;
    IF current_case.version IS DISTINCT FROM p_version THEN
        RETURN jsonb_build_object('code', 'version_conflict');
    END IF;
    IF current_case.state <> 'open' THEN
        RETURN jsonb_build_object('code', 'state_conflict');
    END IF;

    escalation_id := gen_random_uuid();
    audit_id := gen_random_uuid()::text;
    occurred := clock_timestamp();
    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
        resource_id, action, outcome, reason_code, reference, versions
    ) VALUES (
        actor.tenant_id, audit_id, occurred, 'quarantine.escalated', actor.user_id::text,
        actor.active_role, 'R11', p_case::text, 'U', 'succeeded', p_reason,
        escalation_id::text, ARRAY[p_version::text, (p_version + 1)::text, '1.1.0']
    );
    INSERT INTO "import".quarantine_escalation (
        tenant_id, program_id, cohort_id, batch_id, case_id, case_version, id,
        actor_id, reason_code, reason_note, occurred_at, replay_key, audit_id
    ) VALUES (
        actor.tenant_id, p_program, p_cohort, current_case.batch_id, p_case, p_version + 1,
        escalation_id, actor.user_id, p_reason, p_note, occurred, p_key, audit_id
    );
    UPDATE "import".quarantine_case
    SET state = 'escalated', version = p_version + 1
    WHERE tenant_id = actor.tenant_id AND id = p_case;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Quarantine case transition was not persisted';
    END IF;
    RETURN jsonb_build_object('id', p_case, 'state', 'escalated', 'version', p_version + 1);
END $$;

REVOKE ALL ON FUNCTION app.quarantine_escalate(text, text, uuid, uuid, uuid, bigint, text, text, uuid)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.quarantine_escalate(text, text, uuid, uuid, uuid, bigint, text, text, uuid)
    TO qisha_app;

RESET ROLE;
