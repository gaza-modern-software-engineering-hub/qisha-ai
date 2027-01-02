-- PR51: API-I-14 to API-I-18, correction of a committed source record (W04-05 section 14, BR-071).
-- Disposable profile only. Requires 025 (staff identity), 057, and 062 to 064.
--
-- The application gets no table access. Each function binds to the session proof and returns a
-- refusal after it audits the denial, so the caller can commit the denial and then raise.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- Approved reason codes. No catalogue is approved for corrections yet, so the table starts empty
-- and every write stays unavailable until an approval is recorded.
CREATE TABLE "import".correction_reason_code (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    operation text NOT NULL CHECK (operation IN ('API-I-14', 'API-I-17', 'API-I-18')),
    code text NOT NULL CHECK (code ~ '^[A-Za-z][A-Za-z0-9_-]{0,63}$'),
    catalogue_id text NOT NULL CHECK (length(btrim(catalogue_id)) > 0),
    catalogue_version text NOT NULL CHECK (length(btrim(catalogue_version)) > 0),
    approval_ref text NOT NULL CHECK (length(btrim(approval_ref)) > 0),
    PRIMARY KEY (tenant_id, operation, code)
);

ALTER TABLE "import".source_record ADD CONSTRAINT source_record_identity UNIQUE (tenant_id, id);

CREATE TABLE "import".correction (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    row_locator integer NOT NULL,
    source_record_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    skill_version_id uuid,
    field text NOT NULL CHECK (field IN ('raw_score', 'assessment_timestamp')),
    old_value text NOT NULL,
    new_value text NOT NULL CHECK (length(new_value) BETWEEN 1 AND 200),
    base_version integer NOT NULL CHECK (base_version >= 1),
    reason_code text NOT NULL,
    reason_note text CHECK (length(reason_note) <= 1000),
    requested_by uuid NOT NULL,
    requested_role text NOT NULL,
    requested_at timestamptz NOT NULL,
    key_digest bytea NOT NULL,
    request_digest bytea NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, requested_by, key_digest),
    UNIQUE (tenant_id, id, requested_by),
    FOREIGN KEY (tenant_id, source_record_id) REFERENCES "import".source_record (tenant_id, id),
    FOREIGN KEY (tenant_id, batch_id, row_locator) REFERENCES measurement.observation (tenant_id, batch_id, row_locator),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.user_account (tenant_id, id)
);
CREATE INDEX correction_scope_idx ON "import".correction (tenant_id, program_id, cohort_id, group_id, id);

CREATE TABLE "import".correction_decision (
    tenant_id uuid NOT NULL,
    correction_id uuid NOT NULL,
    decision text NOT NULL CHECK (decision IN ('approved', 'rejected')),
    requested_by uuid NOT NULL,
    decided_by uuid NOT NULL,
    decided_role text NOT NULL,
    reason_code text NOT NULL,
    reason_note text CHECK (length(reason_note) <= 1000),
    stale_run_ids uuid[] NOT NULL,
    decided_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, correction_id),
    CHECK (decided_by <> requested_by),
    FOREIGN KEY (tenant_id, correction_id, requested_by) REFERENCES "import".correction (tenant_id, id, requested_by),
    FOREIGN KEY (tenant_id, decided_by) REFERENCES core.user_account (tenant_id, id)
);
ALTER TABLE measure.observation_version ADD CONSTRAINT observation_version_correction
    FOREIGN KEY (tenant_id, correction_id) REFERENCES "import".correction (tenant_id, id);

DO $$
DECLARE made regclass;
BEGIN
    FOREACH made IN ARRAY ARRAY['"import".correction_reason_code', '"import".correction',
                                '"import".correction_decision']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', made);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', made);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())', made);
        EXECUTE format('CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION "import".reject_commit_record_change()', made);
        EXECUTE format('CREATE TRIGGER immutable_history_all BEFORE TRUNCATE ON %s
            FOR EACH STATEMENT EXECUTE FUNCTION "import".reject_commit_truncate()', made);
        EXECUTE format('REVOKE ALL ON %s FROM PUBLIC, qisha_app, qisha_worker', made);
    END LOOP;
END $$;

-- The one source record that a command of this transaction works on. Definer functions share one
-- role, so without it every one of them could read every record of the tenant.
CREATE TABLE "import".correction_read_context (
    backend integer NOT NULL,
    transaction_id bigint NOT NULL,
    tenant_id uuid NOT NULL,
    source_record_id uuid NOT NULL,
    batch_id uuid,
    row_locator integer,
    PRIMARY KEY (backend, transaction_id)
);
ALTER TABLE "import".correction_read_context ENABLE ROW LEVEL SECURITY;
ALTER TABLE "import".correction_read_context FORCE ROW LEVEL SECURITY;
REVOKE ALL ON "import".correction_read_context FROM PUBLIC, qisha_app, qisha_worker;
CREATE POLICY exact_transaction_owner ON "import".correction_read_context TO qisha_f05_03_owner
    USING (session_user = 'qisha_app' AND tenant_id = app.current_tenant() AND backend = pg_backend_pid()
           AND transaction_id = txid_current())
    WITH CHECK (session_user = 'qisha_app' AND tenant_id = app.current_tenant() AND backend = pg_backend_pid()
                AND transaction_id = txid_current());
CREATE POLICY correction_source ON "import".source_record FOR SELECT TO qisha_f05_03_owner
    USING (EXISTS (SELECT 1 FROM "import".correction_read_context c
                   WHERE (c.tenant_id, c.source_record_id) = (source_record.tenant_id, source_record.id)));
CREATE POLICY correction_observation ON measurement.observation FOR SELECT TO qisha_f05_03_owner
    USING (EXISTS (SELECT 1 FROM "import".correction_read_context c WHERE (c.tenant_id, c.batch_id, c.row_locator)
                   = (observation.tenant_id, observation.batch_id, observation.row_locator)));

-- The status event of an approved correction belongs to the approval transaction, which holds no
-- worker lease. Every other status event still needs one. The application login has no INSERT.
CREATE POLICY correction_status_read ON "import".record_status_event FOR SELECT TO qisha_f05_03_owner
    USING (EXISTS (SELECT 1 FROM "import".correction_read_context c WHERE (c.tenant_id, c.batch_id, c.row_locator)
                   = (record_status_event.tenant_id, record_status_event.batch_id, record_status_event.row_locator)));
CREATE POLICY correction_status_add ON "import".record_status_event FOR INSERT TO qisha_f05_03_owner
    WITH CHECK (status = 'corrected' AND provenance = 'correction'
        AND EXISTS (SELECT 1 FROM "import".correction_read_context c WHERE (c.tenant_id, c.batch_id, c.row_locator)
                    = (record_status_event.tenant_id, record_status_event.batch_id, record_status_event.row_locator)));
CREATE FUNCTION "import".correction_close() RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
    DELETE FROM "import".correction_read_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current()
$$;
CREATE FUNCTION "import".correction_open(t uuid, p_source uuid) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    PERFORM "import".correction_close();
    IF p_source IS NOT NULL THEN
        INSERT INTO "import".correction_read_context VALUES (pg_backend_pid(), txid_current(), t, p_source);
        UPDATE "import".correction_read_context c SET batch_id = s.batch_id, row_locator = s.row_locator
        FROM "import".source_record s WHERE (s.tenant_id, s.id) = (t, p_source)
          AND c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
    END IF;
END $$;
DROP TRIGGER fence_status ON "import".record_status_event;
CREATE CONSTRAINT TRIGGER fence_status AFTER INSERT ON "import".record_status_event
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (NOT (NEW.status = 'corrected' AND NEW.provenance = 'correction' AND session_user = 'qisha_app'))
    EXECUTE FUNCTION "import".fence();

CREATE FUNCTION "import".correction_audit(
    t uuid, p_actor uuid, p_role text, p_event text, p_correction uuid, p_outcome text, p_reason text,
    p_coi text DEFAULT NULL, p_reference text DEFAULT NULL
) RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   resource_id, action, outcome, reason_code, policy_version, coi_result, reference)
    VALUES (t, gen_random_uuid()::text, clock_timestamp(),
            CASE WHEN p_outcome = 'denied' THEN 'access.decision' ELSE p_event END, p_actor::text, p_role, 'R11',
            p_correction::text, p_event, p_outcome, p_reason, 'qisha-access-matrix-1.0.0', p_coi, p_reference)
$$;

-- p_reason is the audited cause; the caller learns only p_code. A refused request has no correction
-- yet, so its event refers to the identifier that the caller named. That says nothing about whether
-- the record exists.
CREATE FUNCTION "import".correction_refused(actor jsonb, p_event text, p_code text, p_reason text DEFAULT NULL,
                                            p_correction uuid DEFAULT NULL, p_source uuid DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF actor IS NOT NULL THEN
        PERFORM "import".correction_audit((actor->>'tenant_id')::uuid, (actor->>'user_id')::uuid,
            actor->>'active_role', p_event, p_correction, 'denied', coalesce(p_reason, p_code), NULL, p_source::text);
    END IF;
    RETURN jsonb_build_object('refusal', p_code);
END $$;

-- The caller's current duty over one group, with a session role that covers it. The assignment is
-- locked and the authority is read again after a lock that may have waited.
CREATE FUNCTION "import".correction_duty(proof text, p_program uuid, p_cohort uuid, p_group uuid) RETURNS boolean
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record; again record; held uuid;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT s.id INTO held FROM core.staff_assignment s
    WHERE (s.tenant_id, s.user_id, s.program_id, s.cohort_id) = (actor.tenant_id, actor.user_id, p_program, p_cohort)
      AND s.duty = CASE actor.active_role WHEN 'MEOfficer' THEN 'me' WHEN 'Trainer' THEN 'trainer'
                                          WHEN 'TrainingManager' THEN 'manager' WHEN 'ExpertApprover' THEN 'reviewer' END
      AND (s.group_id IS NULL OR s.group_id = p_group)
      AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
    ORDER BY s.group_id NULLS FIRST, s.id LIMIT 1 FOR SHARE;
    IF NOT FOUND THEN
        RETURN false;
    END IF;
    SELECT * INTO again FROM app.lock_int001_session(proof);
    RETURN FOUND AND again.active_role = actor.active_role
        AND EXISTS (SELECT 1 FROM int001_private.session_scope(
                        actor.tenant_id, actor.session_id, p_program, p_cohort, p_group))
        AND EXISTS (SELECT 1 FROM core.staff_assignment s WHERE (s.tenant_id, s.id) = (actor.tenant_id, held)
                    AND s.revoked_at IS NULL AND s.validity @> clock_timestamp());
END $$;

CREATE FUNCTION "import".correction_reason(t uuid, p_operation text, p_code text) RETURNS text
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN count(*) = 0 THEN 'unavailable'
                WHEN coalesce(bool_or(r.code = p_code), false) THEN NULL ELSE 'validation_failed' END
    FROM "import".correction_reason_code r WHERE (r.tenant_id, r.operation) = (t, p_operation)
$$;

-- The new value in the form of its column, by the rules that T-08 import validation applies.
CREATE FUNCTION "import".correction_value_valid(p_field text, p_value text, p_validation jsonb) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path = pg_catalog AS $$
DECLARE mark text := coalesce(p_validation->>'separator', '.'); plain text; bounds jsonb := p_validation->'bounds';
BEGIN
    IF p_field = 'assessment_timestamp' THEN
        RETURN p_value ~ ('^[12][0-9]{3}-[01][0-9]-[0-3][0-9]T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]'
                          || '([.][0-9]{1,6})?(Z|[+-](0[0-9]|1[0-4]):[0-5][0-9])$')
           AND pg_input_is_valid(p_value, 'timestamp with time zone');
    ELSIF p_field IS DISTINCT FROM 'raw_score' OR mark NOT IN ('.', ',')
          OR p_value !~ ('^-?[0-9]{1,15}([' || mark || '][0-9]{1,10})?$') THEN
        RETURN false;
    END IF;
    plain := replace(p_value, mark, '.');
    IF jsonb_typeof(bounds) IS DISTINCT FROM 'array' THEN
        RETURN p_validation->>'measurement_mode' IS NOT DISTINCT FROM 'raw_units';
    END IF;
    RETURN pg_input_is_valid(bounds->>0, 'numeric') AND pg_input_is_valid(bounds->>1, 'numeric')
       AND plain::numeric BETWEEN (bounds->>0)::numeric AND (bounds->>1)::numeric;
END $$;

-- Whether an ExpertApprover may read and decide a correction that bears on a competency decision.
-- API-I-17 gives the approval to the Expert, but R11 and API-I-16 give the Expert no read, and nobody
-- approves a change that they cannot see. False until the Product Owner decides; a migration that
-- records that decision replaces this body.
CREATE FUNCTION "import".correction_expert_decides() RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$ SELECT false $$;

-- The M&E officer of the scope and the requester see the change and its reasons. A Training Manager
-- sees the status only (R11 R:S, redacted).
CREATE FUNCTION "import".correction_view(c "import".correction, p_redacted boolean) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('id', c.id, 'state', coalesce(d.decision, 'requested'),
                              'version', CASE WHEN d.decision IS NULL THEN 1 ELSE 2 END)
        || CASE WHEN p_redacted THEN '{}' ELSE jsonb_build_object('source_record_id', c.source_record_id,
               'field', c.field, 'old_value', c.old_value, 'new_value', c.new_value, 'requested_by', c.requested_by,
               'reason', jsonb_strip_nulls(jsonb_build_object('code', c.reason_code, 'note', c.reason_note)),
               'stale_run_ids', to_jsonb(coalesce(d.stale_run_ids, '{}'))) END
        || CASE WHEN NOT p_redacted AND d.decision = 'approved'
                THEN jsonb_build_object('approved_by', d.decided_by) ELSE '{}' END
        || CASE WHEN NOT p_redacted AND d.decision IS NOT NULL
                THEN jsonb_build_object('decision_reason', jsonb_strip_nulls(jsonb_build_object(
                    'code', d.reason_code, 'note', d.reason_note))) ELSE '{}' END
    FROM (SELECT 1) one LEFT JOIN "import".correction_decision d ON (d.tenant_id, d.correction_id) = (c.tenant_id, c.id)
$$;

-- API-I-14. Every scope and version comes from the stored record, never from the request.
CREATE FUNCTION app.m05_request_correction(
    proof text, csrf text, key text, p_source uuid, p_field text, p_value text, p_code text, p_note text
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; who jsonb; record_row record; prior "import".correction; made "import".correction; head record;
        refusal text; digest bytea; known boolean; cells jsonb; event constant text := 'correction.requested';
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Correction unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN "import".correction_refused(NULL, event, 'unauthenticated');
    END IF;
    who := to_jsonb(actor);
    IF app.int001_csrf_valid(proof, csrf) IS DISTINCT FROM true THEN
        RETURN "import".correction_refused(who, event, 'csrf_rejected', NULL, NULL, p_source);
    ELSIF actor.active_role NOT IN ('MEOfficer', 'Trainer') THEN
        RETURN "import".correction_refused(who, event, 'forbidden', 'no_rule', NULL, p_source);
    ELSIF coalesce(length(key), 0) NOT BETWEEN 1 AND 128 THEN
        RETURN "import".correction_refused(who, event, 'validation_failed', NULL, NULL, p_source);
    END IF;
    PERFORM "import".correction_open(actor.tenant_id, p_source);
    SELECT b.id AS batch_id, b.program_id, b.cohort_id, b.destination, sr.row_locator, sr.cells,
           b.validation->'result'->'fates'->>(sr.row_locator - 1) = 'accepted' AND o.status = 'accepted' AS observed,
           CASE WHEN pg_input_is_valid(b.destination#>>'{scope,group_id}', 'uuid')
                THEN (b.destination#>>'{scope,group_id}')::uuid END AS group_id
    INTO record_row FROM "import".source_record sr
    JOIN "import".import_batch b ON (b.tenant_id, b.id) = (sr.tenant_id, sr.batch_id) AND b.state = 'committed'
    LEFT JOIN measurement.observation o
      ON (o.tenant_id, o.batch_id, o.row_locator) = (sr.tenant_id, sr.batch_id, sr.row_locator)
    WHERE (sr.tenant_id, sr.id) = (actor.tenant_id, p_source);
    known := FOUND;
    PERFORM "import".correction_close();
    -- Unknown, foreign, uncommitted and out of scope are one answer.
    IF NOT known OR record_row.group_id IS NULL OR NOT "import".correction_duty(
            proof, record_row.program_id, record_row.cohort_id, record_row.group_id) THEN
        RETURN "import".correction_refused(who, event, 'not_found', 'scope_denied', NULL, p_source);
    END IF;
    digest := sha256(convert_to(jsonb_build_array(p_source, p_field, p_value, p_code, p_note)::text, 'UTF8'));
    PERFORM pg_advisory_xact_lock(hashtextextended(
        format('%s:%s:API-I-14:%s', actor.tenant_id, actor.user_id, key), 65));
    SELECT * INTO prior FROM "import".correction c
    WHERE (c.tenant_id, c.requested_by, c.key_digest)
        = (actor.tenant_id, actor.user_id, sha256(convert_to(key, 'UTF8')));
    IF FOUND THEN
        IF prior.request_digest <> digest THEN
            RETURN "import".correction_refused(who, event, 'idempotency_key_reused', NULL, prior.id, p_source);
        END IF;
        RETURN jsonb_build_object('resource', "import".correction_view(prior, false), 'replayed', true);
    END IF;
    refusal := "import".correction_reason(actor.tenant_id, 'API-I-14', p_code);
    IF refusal IS NOT NULL THEN
        RETURN "import".correction_refused(who, event, refusal, 'reason_catalogue', NULL, p_source);
    ELSIF record_row.observed IS NOT TRUE THEN
        RETURN "import".correction_refused(who, event, 'state_conflict', 'no_observation', NULL, p_source);
    END IF;
    -- An approval holds this lock exclusively, so the version and the cells belong together.
    PERFORM pg_advisory_xact_lock_shared(measure.batch_lock_key(record_row.batch_id));
    SELECT v.obs_version, v.cells INTO head FROM measure.observation_version v
    WHERE (v.tenant_id, v.batch_id, v.row_locator) = (actor.tenant_id, record_row.batch_id, record_row.row_locator)
    ORDER BY v.obs_version DESC LIMIT 1;
    cells := coalesce(head.cells, record_row.cells);
    IF p_field IS NULL OR p_field NOT IN ('raw_score', 'assessment_timestamp') OR NOT cells ? p_field
       OR p_value IS NULL OR cells->>p_field = p_value OR length(p_note) > 1000
       OR "import".correction_value_valid(p_field, p_value, record_row.destination->'validation') IS NOT TRUE THEN
        RETURN "import".correction_refused(who, event, 'validation_failed', NULL, NULL, p_source);
    END IF;
    INSERT INTO "import".correction (tenant_id, program_id, cohort_id, group_id, batch_id, row_locator,
        source_record_id, trainee_id, skill_version_id, field, old_value, new_value, base_version, reason_code, reason_note,
        requested_by, requested_role, requested_at, key_digest, request_digest)
    VALUES (actor.tenant_id, record_row.program_id, record_row.cohort_id, record_row.group_id, record_row.batch_id,
        record_row.row_locator, p_source,
        (record_row.destination#>'{validation,eligible}'->>(cells->>'trainee_pseudo_id'))::uuid,
        (record_row.destination#>>'{versions,skills,id}')::uuid, p_field, cells->>p_field, p_value,
        coalesce(head.obs_version, 1),
        p_code, p_note, actor.user_id, actor.active_role, clock_timestamp(),
        sha256(convert_to(key, 'UTF8')), digest)
    RETURNING * INTO made;
    PERFORM "import".correction_audit(actor.tenant_id, actor.user_id, actor.active_role, event, made.id,
                                      'succeeded', p_code);
    RETURN jsonb_build_object('resource', "import".correction_view(made, false), 'replayed', false);
END $$;

-- Who entered or approved the values that corrections gave a batch, or one record of it. The correction
-- being decided is not an earlier one: a repeated decision gets the answer for its version or state.
CREATE FUNCTION "import".correction_authors(t uuid, p_batch uuid, p_source uuid, p_except uuid) RETURNS uuid[]
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT ARRAY(SELECT DISTINCT who.id FROM "import".correction c
        JOIN "import".correction_decision d ON (d.tenant_id, d.correction_id) = (c.tenant_id, c.id)
        CROSS JOIN LATERAL (VALUES (c.requested_by), (d.decided_by)) who(id)
        WHERE (c.tenant_id, c.batch_id, d.decision) = (t, p_batch, 'approved')
          AND (p_source IS NULL OR c.source_record_id = p_source) AND c.id IS DISTINCT FROM p_except)
$$;

-- API-I-17 and API-I-18. The approval writes the new observation version, the 'corrected' status,
-- the stale marks and the recompute job in this one transaction, or nothing.
CREATE FUNCTION app.m05_decide_correction(
    proof text, csrf text, p_id uuid, p_version integer, p_decision text, p_code text, p_note text
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; who jsonb; c "import".correction; batch record; source record; refusal text; impact boolean;
        standing text; applied jsonb; cells jsonb; approving boolean := p_decision = 'approved';
        event text := 'correction.' || p_decision;
BEGIN
    IF session_user <> 'qisha_app' OR p_decision IS NULL OR p_decision NOT IN ('approved', 'rejected') THEN
        RAISE EXCEPTION 'Correction unavailable' USING ERRCODE = '42501';
    ELSIF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Corrections require read committed isolation' USING ERRCODE = '25000';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN "import".correction_refused(NULL, event, 'unauthenticated');
    END IF;
    who := to_jsonb(actor);
    IF app.int001_csrf_valid(proof, csrf) IS DISTINCT FROM true THEN
        RETURN "import".correction_refused(who, event, 'csrf_rejected', NULL, p_id);
    ELSIF NOT (actor.active_role = 'MEOfficer' OR approving AND actor.active_role = 'ExpertApprover') THEN
        RETURN "import".correction_refused(who, event, 'forbidden', 'no_rule', p_id);
    END IF;
    SELECT * INTO c FROM "import".correction x WHERE (x.tenant_id, x.id) = (actor.tenant_id, p_id);
    IF NOT FOUND OR NOT "import".correction_duty(proof, c.program_id, c.cohort_id, c.group_id) THEN
        RETURN "import".correction_refused(who, event, 'not_found', 'scope_denied', p_id);
    ELSIF actor.fresh_step_up IS NOT TRUE THEN
        RETURN "import".correction_refused(who, event, 'reauth_required', NULL, p_id);
    END IF;
    -- Two decisions on one correction, then the identity records of everyone involved.
    PERFORM pg_advisory_xact_lock(hashtextextended(c.id::text, 66));
    PERFORM 1 FROM int001_private.authority_fence f WHERE f.tenant_id = actor.tenant_id FOR SHARE;
    impact := competency.correction_impact(c.tenant_id, c.program_id, c.trainee_id, c.skill_version_id);
    IF approving THEN
        IF impact <> (actor.active_role = 'ExpertApprover') THEN
            RETURN "import".correction_refused(who, event, 'forbidden',
                CASE WHEN impact THEN 'competency_impact' ELSE 'no_rule' END, p_id);
        ELSIF impact AND NOT "import".correction_expert_decides() THEN
            RETURN "import".correction_refused(who, event, 'forbidden', 'expert_read_undecided', p_id);
        END IF;
    END IF;
    SELECT b.creator, b.requested_by INTO batch FROM "import".import_batch b
    WHERE (b.tenant_id, b.id) = (c.tenant_id, c.batch_id);
    standing := decision.independence(c.tenant_id, actor.user_id,
                                      ARRAY[c.requested_by, batch.creator, batch.requested_by]
        || "import".correction_authors(c.tenant_id, c.batch_id, c.source_record_id, c.id)
        || CASE WHEN impact THEN competency.correction_parties(c.tenant_id, c.program_id, c.trainee_id, c.skill_version_id)
                ELSE '{}' END);
    IF standing <> 'clear' THEN
        RETURN "import".correction_refused(who, event,
            CASE standing WHEN 'conflict' THEN 'separation_of_duties' ELSE 'forbidden' END,
            CASE standing WHEN 'conflict' THEN 'separation_of_duties' ELSE 'identity_unverified' END, p_id);
    ELSIF p_version IS NULL THEN
        RETURN "import".correction_refused(who, event, 'precondition_required', NULL, p_id);
    ELSIF p_version <> ("import".correction_view(c, true)->>'version')::integer THEN
        RETURN "import".correction_refused(who, event, 'precondition_failed', NULL, p_id);
    ELSIF p_version <> 1 THEN
        RETURN "import".correction_refused(who, event, 'state_conflict', NULL, p_id);
    END IF;
    refusal := "import".correction_reason(actor.tenant_id,
        CASE WHEN approving THEN 'API-I-17' ELSE 'API-I-18' END, p_code);
    IF refusal IS NOT NULL OR length(p_note) > 1000 THEN
        RETURN "import".correction_refused(who, event, coalesce(refusal, 'validation_failed'), 'reason_catalogue', p_id);
    END IF;
    IF approving THEN
        PERFORM "import".correction_open(c.tenant_id, c.source_record_id);
        SELECT sr.cells INTO source FROM "import".source_record sr
        WHERE (sr.tenant_id, sr.id) = (c.tenant_id, c.source_record_id);
        SELECT v.cells INTO cells FROM measure.observation_version v
        WHERE (v.tenant_id, v.batch_id, v.row_locator, v.obs_version)
            = (c.tenant_id, c.batch_id, c.row_locator, c.base_version);
        applied := measure.apply_correction(c.tenant_id, c.batch_id, c.row_locator, c.source_record_id, c.id,
            c.base_version, coalesce(cells, source.cells) || jsonb_build_object(c.field, c.new_value),
            c.trainee_id, c.skill_version_id, actor.user_id, actor.active_role);
        IF applied IS NULL THEN
            PERFORM "import".correction_close();
            RETURN "import".correction_refused(who, event, 'state_conflict', 'superseded_version', p_id);
        END IF;
        INSERT INTO "import".record_status_event (tenant_id, batch_id, row_locator, version, status, provenance)
        SELECT c.tenant_id, c.batch_id, c.row_locator, max(e.version) + 1, 'corrected', 'correction'
        FROM "import".record_status_event e
        WHERE (e.tenant_id, e.batch_id, e.row_locator) = (c.tenant_id, c.batch_id, c.row_locator);
        PERFORM "import".correction_close();
    END IF;
    INSERT INTO "import".correction_decision VALUES (c.tenant_id, c.id, p_decision, c.requested_by, actor.user_id,
        actor.active_role, p_code, p_note,
        ARRAY(SELECT jsonb_array_elements_text(applied->'stale_run_ids')::uuid), clock_timestamp());
    PERFORM "import".correction_audit(actor.tenant_id, actor.user_id, actor.active_role, event, c.id,
                                      'succeeded', p_code, 'clear');
    RETURN jsonb_build_object('resource', "import".correction_view(c, false), 'replayed', false);
END $$;

-- API-I-16: an M&E officer of the scope, or the requester. An Expert, once that is decided, reads
-- only an undecided correction that needs an Expert.
CREATE FUNCTION app.m05_read_correction(proof text, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; c "import".correction; event constant text := 'correction.read';
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Correction unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN "import".correction_refused(NULL, event, 'unauthenticated');
    ELSIF NOT (actor.active_role IN ('MEOfficer', 'Trainer')
               OR actor.active_role = 'ExpertApprover' AND "import".correction_expert_decides()) THEN
        RETURN "import".correction_refused(to_jsonb(actor), event, 'forbidden', 'no_rule', p_id);
    END IF;
    SELECT * INTO c FROM "import".correction x WHERE (x.tenant_id, x.id) = (actor.tenant_id, p_id);
    IF NOT FOUND OR actor.active_role = 'Trainer' AND c.requested_by <> actor.user_id
       OR actor.active_role = 'ExpertApprover' AND (
           ("import".correction_view(c, true)->>'state') <> 'requested'
           OR NOT competency.correction_impact(c.tenant_id, c.program_id, c.trainee_id, c.skill_version_id))
       OR NOT "import".correction_duty(proof, c.program_id, c.cohort_id, c.group_id) THEN
        RETURN "import".correction_refused(to_jsonb(actor), event, 'not_found', 'scope_denied', p_id);
    END IF;
    RETURN jsonb_build_object('resource', "import".correction_view(c, false));
END $$;

-- API-I-15, in identifier order. Each scope is authorized once, before any row is counted.
CREATE FUNCTION app.m05_list_corrections(proof text, p_state text, p_after uuid, p_limit integer) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; scope record; held jsonb := '[]'; found_rows jsonb; event constant text := 'correction.read';
BEGIN
    IF session_user <> 'qisha_app' OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 201 THEN
        RAISE EXCEPTION 'Correction unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN "import".correction_refused(NULL, event, 'unauthenticated');
    ELSIF actor.active_role NOT IN ('MEOfficer', 'Trainer', 'TrainingManager') THEN
        RETURN "import".correction_refused(to_jsonb(actor), event, 'forbidden', 'no_rule');
    END IF;
    FOR scope IN SELECT DISTINCT c.program_id, c.cohort_id, c.group_id FROM "import".correction c
                 WHERE c.tenant_id = actor.tenant_id LOOP
        IF "import".correction_duty(proof, scope.program_id, scope.cohort_id, scope.group_id) THEN
            held := held || to_jsonb(scope);
        END IF;
    END LOOP;
    SELECT coalesce(jsonb_agg(page.view ORDER BY page.id), '[]') INTO found_rows FROM (
        SELECT c.id, "import".correction_view(c, actor.active_role = 'TrainingManager') AS view
        FROM "import".correction c
        JOIN jsonb_to_recordset(held) h(program_id uuid, cohort_id uuid, group_id uuid)
          ON (h.program_id, h.cohort_id, h.group_id) = (c.program_id, c.cohort_id, c.group_id)
        LEFT JOIN "import".correction_decision d ON (d.tenant_id, d.correction_id) = (c.tenant_id, c.id)
        WHERE c.tenant_id = actor.tenant_id AND (p_after IS NULL OR c.id > p_after)
          AND (p_state IS NULL OR coalesce(d.decision, 'requested') = p_state)
          AND (actor.active_role <> 'Trainer' OR c.requested_by = actor.user_id)
        ORDER BY c.id LIMIT p_limit) page;
    RETURN jsonb_build_object('data', found_rows);
END $$;

-- A command that failed in the database left nothing behind, not even its denial. The caller records
-- that here, in a new transaction. The event carries identifiers only.
CREATE FUNCTION app.m05_record_correction_fault(proof text, p_event text, p_correction uuid, p_source uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    IF session_user <> 'qisha_app' OR p_event IS NULL
       OR p_event NOT IN ('correction.requested', 'correction.approved', 'correction.rejected', 'correction.read') THEN
        RAISE EXCEPTION 'Correction unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF FOUND THEN
        PERFORM "import".correction_audit(actor.tenant_id, actor.user_id, actor.active_role, p_event, p_correction,
                                          'failed', 'storage_refused', NULL, p_source::text);
    END IF;
END $$;

DO $$
DECLARE made regprocedure;
BEGIN
    FOR made IN SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'import' AND p.proname LIKE 'correction\_%'
                   OR n.nspname = 'app' AND p.proname IN ('m05_request_correction', 'm05_decide_correction',
                                                          'm05_read_correction', 'm05_list_corrections',
                                                          'm05_record_correction_fault') LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, qisha_app', made);
        IF made::text LIKE 'app.%' THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO qisha_app', made);
        END IF;
    END LOOP;
END $$;
RESET ROLE;
