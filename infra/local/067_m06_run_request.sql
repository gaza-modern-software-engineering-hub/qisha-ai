-- API-M-01 and the calc.run job (W04-05 section 10, W04-06 sections 2 and 6.1). Disposable profile only.
-- Requires 062. An M&E officer names versions; the server finds the committed observations that were
-- validated against exactly those versions, and a leased worker computes the run.
-- The contract's proposal to let a Training Manager do this is not approved, so that role is refused.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

ALTER TABLE core.job DROP CONSTRAINT job_type_check,
    ADD CONSTRAINT job_type_check
        CHECK (type IN ('import.validate', 'import.commit', 'calc.recompute_stale', 'calc.run'));

-- run_id is the run that will be made ('requested', 'joined'), that exists ('existing') or whose
-- recomputation is outstanding ('recompute').
CREATE TABLE measure.run_request (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid NOT NULL,
    roster_version_id uuid NOT NULL,
    run_id uuid NOT NULL,
    job_id uuid,
    outcome text NOT NULL CHECK (outcome IN ('requested', 'joined', 'existing', 'recompute')),
    actor_id uuid NOT NULL,
    actor_role text NOT NULL,
    key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
    request_digest bytea NOT NULL CHECK (octet_length(request_digest) = 32),
    requested_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, actor_id, key_digest),
    CHECK ((job_id IS NULL) = (outcome = 'existing')),
    FOREIGN KEY (tenant_id, job_id) REFERENCES core.job (tenant_id, id)
);
CREATE UNIQUE INDEX run_request_job ON measure.run_request (tenant_id, job_id) WHERE outcome = 'requested';
CREATE INDEX run_request_run ON measure.run_request (tenant_id, run_id);
-- The scope whose committed batches the current transaction may search.
CREATE TABLE measure.run_request_context (
    backend integer NOT NULL,
    transaction_id bigint NOT NULL,
    tenant_id uuid NOT NULL,
    scope jsonb NOT NULL,
    PRIMARY KEY (backend, transaction_id)
);
ALTER TABLE measure.run_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE measure.run_request FORCE ROW LEVEL SECURITY;
ALTER TABLE measure.run_request_context ENABLE ROW LEVEL SECURITY;
ALTER TABLE measure.run_request_context FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON measure.run_request TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY closed_job_read ON measure.run_request FOR SELECT TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher'
        AND f05_03_private.job_closed_here(tenant_id, job_id));
CREATE POLICY exact_transaction_owner ON measure.run_request_context TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant() AND backend = pg_backend_pid() AND transaction_id = txid_current())
    WITH CHECK (tenant_id = app.current_tenant() AND backend = pg_backend_pid() AND transaction_id = txid_current());
CREATE POLICY run_request_reader ON "import".import_batch FOR SELECT TO qisha_f05_03_owner
    USING (state = 'committed' AND EXISTS (
        SELECT 1 FROM measure.run_request_context c
        WHERE (c.backend, c.transaction_id, c.tenant_id) = (pg_backend_pid(), txid_current(), import_batch.tenant_id)
          AND c.scope = import_batch.destination->'scope'));
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON measure.run_request
    FOR EACH ROW EXECUTE FUNCTION measure.reject_history_change();
CREATE TRIGGER immutable_history_all BEFORE TRUNCATE ON measure.run_request
    FOR EACH STATEMENT EXECUTE FUNCTION measure.reject_truncate();
REVOKE ALL ON measure.run_request, measure.run_request_context FROM PUBLIC, qisha_app, qisha_worker;

-- p_reason is the audited cause; the caller learns only p_code.
CREATE FUNCTION measure.run_refused(actor jsonb, p_event text, p_code text, p_reason text) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   action, outcome, reason_code, policy_version)
    VALUES ((actor->>'tenant_id')::uuid, gen_random_uuid()::text, clock_timestamp(),
            CASE p_event WHEN 'calc.run_rejected' THEN p_event ELSE 'access.decision' END,
            actor->>'user_id', actor->>'active_role', 'R13', p_event, 'denied', p_reason, 'qisha-access-matrix-1.0.0');
    RETURN jsonb_build_object('refusal', p_code);
END $$;

-- The canonical content of the versions that a committed destination names, with their independent
-- approvals. A version without its approval, or with other content, is left out.
CREATE FUNCTION measure.approved_definitions(t uuid, p_scope jsonb, p_versions jsonb) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(jsonb_object_agg(v.key, jsonb_build_object(
               'content', d.content_canonical, 'approval_time', e.occurred_at)), '{}'::jsonb)
    FROM jsonb_each(p_versions) v
    JOIN defs.skill_version d ON d.tenant_id = t AND d.id = (v.value->>'id')::uuid AND d.kind = v.key
      AND d.content_sha256 = v.value->>'sha256' AND d.status IN ('approved', 'retired')
      AND d.program_id = (p_scope->>'program_id')::uuid AND d.cohort_id = (p_scope->>'cohort_id')::uuid
      AND (d.group_id IS NULL OR d.group_id = (p_scope->>'group_id')::uuid)
      AND encode(sha256(convert_to(d.content_canonical, 'UTF8')), 'hex') = d.content_sha256
    JOIN defs.definition_approval a ON (a.tenant_id, a.artifact_id, a.content_sha256) = (d.tenant_id, d.id, d.content_sha256)
      AND a.drafted_by = d.drafted_by AND a.approved_by = d.approved_by AND a.drafted_by <> a.approved_by
    JOIN audit.audit_event e ON (e.tenant_id, e.id) = (a.tenant_id, a.audit_ref) AND e.outcome = 'succeeded'
$$;

-- Who asked for the calculation of a run, or for a calculation or recomputation that led to it. Asking
-- for a run that already existed caused none.
CREATE FUNCTION measure.run_requesters(t uuid, p_run uuid) RETURNS uuid[]
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH RECURSIVE line(id, job_id) AS (
        SELECT p_run, NULL::uuid
        UNION ALL
        SELECT s.run_id, s.job_id FROM line JOIN measure.run_successor s ON (s.tenant_id, s.successor_id) = (t, line.id)
    ) SELECT ARRAY(
        SELECT q.actor_id FROM line JOIN measure.run_request q
          ON (q.tenant_id, q.run_id) = (t, line.id) AND q.outcome <> 'existing'
        UNION
        SELECT r.requested_by FROM line JOIN measure.recompute_request r ON (r.tenant_id, r.job_id) = (t, line.job_id))
$$;

-- 'queued' or 'running' while a job still works on the request, else NULL.
CREATE FUNCTION measure.run_execution(p measure.run_request) RETURNS text
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT CASE j.state WHEN 'ready' THEN 'queued' WHEN 'leased' THEN 'running' END FROM core.job j
    WHERE j.tenant_id = p.tenant_id AND j.state IN ('ready', 'leased')
      AND (j.id = p.job_id OR p.outcome = 'recompute' AND EXISTS (
          SELECT 1 FROM measure.recompute_request r
          WHERE (r.tenant_id, r.job_id, r.batch_id) = (j.tenant_id, j.id, p.batch_id)))
    ORDER BY j.state LIMIT 1
$$;

CREATE FUNCTION app.m06_request_run(
    proof text, csrf text, key text, p_kind text, p_program uuid, p_cohort uuid, p_group uuid, p_versions jsonb
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; who jsonb; scope jsonb; digest bytea; made measure.run_request; source record; found_count integer;
        base record; event constant text := 'calc.run_requested';
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Calculation unavailable' USING ERRCODE = '42501';
    ELSIF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Run requests require read committed isolation' USING ERRCODE = '25000';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN jsonb_build_object('refusal', 'unauthenticated');
    END IF;
    who := to_jsonb(actor);
    IF app.int001_csrf_valid(proof, csrf) IS DISTINCT FROM true THEN
        RETURN measure.run_refused(who, event, 'csrf_rejected', 'csrf_rejected');
    ELSIF actor.active_role <> 'MEOfficer' THEN
        RETURN measure.run_refused(who, event, 'forbidden', 'no_rule');
    ELSIF coalesce(length(key), 0) NOT BETWEEN 1 AND 128 THEN
        RETURN measure.run_refused(who, event, 'validation_failed', 'validation_failed');
    ELSIF p_cohort IS NULL OR p_group IS NULL OR p_versions->>'roster_version_id' IS NULL THEN
        -- A run belongs to one frozen roster, whose scope has all of these parts.
        RETURN measure.run_refused(who, 'calc.run_rejected', 'validation_failed', 'missing_frozen_roster_scope');
    END IF;
    scope := jsonb_build_object('tenant_id', actor.tenant_id, 'program_id', p_program, 'cohort_id', p_cohort,
                                'group_id', p_group, 'roster_version_id', p_versions->>'roster_version_id');
    -- The scope comes before every comparison (BR-089).
    BEGIN
        PERFORM measure.authorize_aggregate_scopes(proof, jsonb_build_array(scope));
    EXCEPTION WHEN insufficient_privilege THEN
        RETURN measure.run_refused(who, event, 'not_found', 'scope_denied');
    END;
    digest := sha256(convert_to(jsonb_build_array(p_kind, scope, p_versions)::text, 'UTF8'));
    PERFORM pg_advisory_xact_lock(hashtextextended(
        format('%s:%s:API-M-01:%s', actor.tenant_id, actor.user_id, key), 67));
    SELECT * INTO made FROM measure.run_request r
    WHERE (r.tenant_id, r.actor_id, r.key_digest) = (actor.tenant_id, actor.user_id, sha256(convert_to(key, 'UTF8')));
    IF FOUND THEN
        IF made.request_digest <> digest THEN
            RETURN measure.run_refused(who, event, 'idempotency_key_reused', 'idempotency_key_reused');
        END IF;
        RETURN jsonb_build_object('id', made.run_id, 'execution', measure.run_execution(made), 'replayed', true);
    END IF;

    INSERT INTO measure.run_request_context VALUES (pg_backend_pid(), txid_current(), actor.tenant_id, scope);
    SELECT count(*) INTO found_count FROM "import".import_batch b
    WHERE b.tenant_id = actor.tenant_id AND b.state = 'committed' AND b.destination->'scope' = scope
      AND measure.batch_versions(b.destination) = p_versions;
    IF found_count = 1 THEN
        SELECT b.id, b.destination, b.destination_digest = b.validation->'snapshot'->>'destination_digest' AS intact
        INTO source FROM "import".import_batch b
        WHERE b.tenant_id = actor.tenant_id AND b.state = 'committed' AND b.destination->'scope' = scope
          AND measure.batch_versions(b.destination) = p_versions;
    END IF;
    DELETE FROM measure.run_request_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
    IF found_count <> 1 THEN
        RETURN measure.run_refused(who, 'calc.run_rejected', 'validation_failed',
            CASE found_count WHEN 0 THEN 'committed_source_unavailable' ELSE 'ambiguous_committed_source' END);
    ELSIF source.intact IS NOT TRUE THEN
        RETURN measure.run_refused(who, 'calc.run_rejected', 'validation_failed', 'snapshot_hash_mismatch');
    ELSIF p_kind IS DISTINCT FROM (CASE WHEN source.destination->'versions' ? 'skill-maps'
                                        THEN 'cohort_skill' ELSE 'cohort_indicator' END) THEN
        RETURN measure.run_refused(who, 'calc.run_rejected', 'validation_failed', 'kind_mismatch');
    ELSIF (SELECT count(*) FROM jsonb_object_keys(
               measure.approved_definitions(actor.tenant_id, scope, source.destination->'versions')))
          <> (SELECT count(*) FROM jsonb_object_keys(source.destination->'versions')) THEN
        RETURN measure.run_refused(who, 'calc.run_rejected', 'validation_failed', 'unapproved_definition');
    END IF;

    -- The lock of corrections, recomputations and first runs of the batch.
    PERFORM pg_advisory_xact_lock(measure.batch_lock_key(source.id));
    made := NULL;
    -- A run of these inputs that is current, else the oldest one that waits for its recomputation.
    -- All runs of a batch share its versions, and a correction makes every earlier one stale.
    SELECT r.id, NOT EXISTS (SELECT 1 FROM measure.result_status_event e
                             WHERE (e.tenant_id, e.run_id) = (r.tenant_id, r.id)) AS is_current INTO base
    FROM measure.calculation_run r
    WHERE (r.tenant_id, r.batch_id) = (actor.tenant_id, source.id)
      AND NOT EXISTS (SELECT 1 FROM measure.run_successor s WHERE (s.tenant_id, s.run_id) = (r.tenant_id, r.id))
    ORDER BY is_current DESC, r.finished_at, r.id LIMIT 1;
    IF FOUND THEN
        made.run_id := base.id;
        made.outcome := CASE WHEN base.is_current THEN 'existing' ELSE 'recompute' END;
        IF NOT base.is_current THEN
            SELECT j.id INTO made.job_id FROM measure.recompute_request r
            JOIN core.job j ON (j.tenant_id, j.id) = (r.tenant_id, r.job_id) AND j.state IN ('ready', 'leased')
            WHERE (r.tenant_id, r.batch_id) = (actor.tenant_id, source.id) ORDER BY j.state LIMIT 1;
            IF NOT FOUND THEN
                INSERT INTO core.job (tenant_id, id, cohort_id, type)
                VALUES (actor.tenant_id, gen_random_uuid(), p_cohort, 'calc.recompute_stale') RETURNING id INTO made.job_id;
                INSERT INTO measure.recompute_request (tenant_id, job_id, batch_id, revision, requested_by, requested_role)
                SELECT actor.tenant_id, made.job_id, source.id, max(v.revision), actor.user_id, actor.active_role
                FROM measure.observation_version v WHERE (v.tenant_id, v.batch_id) = (actor.tenant_id, source.id);
            END IF;
        END IF;
    ELSE
        SELECT r.run_id, r.job_id INTO made.run_id, made.job_id FROM measure.run_request r
        JOIN core.job j ON (j.tenant_id, j.id) = (r.tenant_id, r.job_id) AND j.state IN ('ready', 'leased')
        WHERE (r.tenant_id, r.batch_id, r.outcome) = (actor.tenant_id, source.id, 'requested') LIMIT 1;
        made.outcome := CASE WHEN FOUND THEN 'joined' ELSE 'requested' END;
        IF made.outcome = 'requested' THEN
            made.run_id := gen_random_uuid();
            INSERT INTO core.job (tenant_id, id, cohort_id, type)
            VALUES (actor.tenant_id, gen_random_uuid(), p_cohort, 'calc.run') RETURNING id INTO made.job_id;
        END IF;
    END IF;
    INSERT INTO measure.run_request (tenant_id, batch_id, program_id, cohort_id, group_id, roster_version_id, run_id,
        job_id, outcome, actor_id, actor_role, key_digest, request_digest, requested_at)
    VALUES (actor.tenant_id, source.id, p_program, p_cohort, p_group, (scope->>'roster_version_id')::uuid, made.run_id,
        made.job_id, made.outcome, actor.user_id, actor.active_role, sha256(convert_to(key, 'UTF8')), digest,
        clock_timestamp()) RETURNING * INTO made;
    PERFORM measure.lineage_audit(actor.tenant_id, actor.user_id, actor.active_role, event, made.run_id,
                                  made.id::text, made.outcome);
    RETURN jsonb_build_object('id', made.run_id, 'execution', measure.run_execution(made), 'replayed', false);
END $$;

-- The version set of a committed destination in the form of the request (VersionSet). One instrument
-- version measures both occasions of a batch, so a pre occurrence implies its instrument.
CREATE FUNCTION measure.batch_versions(p_destination jsonb) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_strip_nulls(jsonb_build_object(
        'roster_version_id', p_destination#>'{scope,roster_version_id}',
        'pre_instrument_version_id', CASE WHEN p_destination#>>'{validation,occurrences,pre}' IS NOT NULL
                                          THEN p_destination#>'{versions,instruments,id}' END,
        'post_instrument_version_id', p_destination#>'{versions,instruments,id}',
        'pre_occurrence_id', p_destination#>'{validation,occurrences,pre}',
        'post_occurrence_id', p_destination#>'{validation,occurrences,post}',
        'map_version_id', p_destination#>'{versions,skill-maps,id}',
        'target_version_id', p_destination#>'{versions,targets,id}',
        'attempt_policy_version_id', p_destination#>'{versions,attempt-policies,id}'))
$$;

-- The status of a run for the officer who requested it, while the scope is still theirs. NULL for
-- everyone else and for an unknown run.
CREATE FUNCTION app.m06_run_operation(proof text, p_run uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; asked measure.run_request;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF session_user <> 'qisha_app' OR NOT FOUND OR actor.active_role <> 'MEOfficer' THEN
        RETURN NULL;
    END IF;
    SELECT * INTO asked FROM measure.run_request r
    WHERE (r.tenant_id, r.run_id, r.actor_id) = (actor.tenant_id, p_run, actor.user_id)
    ORDER BY r.requested_at DESC LIMIT 1;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    BEGIN
        PERFORM measure.authorize_aggregate_scopes(proof, jsonb_build_array(jsonb_build_object(
            'tenant_id', asked.tenant_id, 'program_id', asked.program_id, 'cohort_id', asked.cohort_id,
            'group_id', asked.group_id, 'roster_version_id', asked.roster_version_id)));
    EXCEPTION WHEN insufficient_privilege THEN
        RETURN NULL;
    END;
    RETURN jsonb_build_object('id', asked.run_id, 'execution', measure.run_execution(asked));
END $$;

-- The request behind the calc.run job that this worker transaction has bound.
CREATE FUNCTION measure.leased_run() RETURNS measure.run_request
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE request measure.run_request;
BEGIN
    IF session_user <> 'qisha_worker' THEN
        RAISE EXCEPTION 'Calculation unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT r.* INTO request FROM app.current_worker_target() target
    JOIN core.job j ON (j.tenant_id, j.id, j.type) = (target.tenant_id, target.job_id, 'calc.run')
    JOIN measure.run_request r ON (r.tenant_id, r.job_id, r.outcome) = (j.tenant_id, j.id, 'requested');
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Calculation unavailable' USING ERRCODE = '42501';
    END IF;
    RETURN request;
END $$;

CREATE FUNCTION measure.batch_revision(t uuid, p_batch uuid) RETURNS bigint
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT coalesce(max(v.revision), 0) FROM measure.observation_version v WHERE (v.tenant_id, v.batch_id) = (t, p_batch)
$$;

-- The worker's input: the stored request is its authority, as an approval is for a recomputation.
CREATE FUNCTION app.m06_run_inputs() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE request measure.run_request := measure.leased_run(); answer jsonb;
BEGIN
    INSERT INTO measure.aggregate_read_context VALUES (pg_backend_pid(), txid_current(), request.tenant_id,
        request.program_id, request.roster_version_id, request.batch_id, request.run_id) ON CONFLICT DO NOTHING;
    -- The revision and the rows come from one snapshot.
    SELECT jsonb_build_object(
        'run_id', request.run_id, 'batch', b.id, 'destination', b.destination, 'destination_sha256', b.destination_digest,
        'validated_sha256', b.validation->'snapshot'->>'destination_digest',
        'revision', measure.batch_revision(b.tenant_id, b.id),
        'members', (SELECT coalesce(jsonb_agg(m.trainee_id ORDER BY m.trainee_id), '[]') FROM core.roster_membership m
                    WHERE (m.tenant_id, m.program_id, m.roster_id)
                        = (r.tenant_id, r.program_id, r.id) AND m.eligible),
        'definitions', measure.approved_definitions(b.tenant_id, b.destination->'scope', b.destination->'versions'),
        'rows', measure.current_rows(b.tenant_id, b.id)) INTO answer
    FROM "import".import_batch b
    JOIN core.roster_version r ON (r.tenant_id, r.program_id, r.cohort_id, r.group_id, r.id)
        = (request.tenant_id, request.program_id, request.cohort_id, request.group_id, request.roster_version_id)
    WHERE (b.tenant_id, b.id, b.state) = (request.tenant_id, request.batch_id, 'committed') AND r.frozen_at IS NOT NULL;
    DELETE FROM measure.aggregate_read_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
    IF answer IS NULL THEN
        RAISE EXCEPTION 'Calculation source unavailable' USING ERRCODE = '22023';
    END IF;
    RETURN answer;
END $$;

-- A JSON value of strings and objects in the typed form of a run manifest (m06/provenance.py).
CREATE FUNCTION measure.manifest_value(p_value jsonb) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
BEGIN
    IF jsonb_typeof(p_value) <> 'object' THEN
        RETURN p_value;
    END IF;
    RETURN jsonb_build_array('dict', (
        SELECT coalesce(jsonb_agg(jsonb_build_array(e.key, measure.manifest_value(e.value)) ORDER BY e.key COLLATE "C"), '[]')
        FROM jsonb_each(p_value) e));
END $$;

-- Save the run, audit it and complete the job in the worker's transaction, whose commit still needs
-- the live lease. 'moved' means that a correction came first; nothing is written then.
CREATE FUNCTION app.m06_finish_run(p_revision bigint, p_run jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE request measure.run_request := measure.leased_run(); target jsonb; digest text; pinned jsonb;
BEGIN
    PERFORM pg_advisory_xact_lock(measure.batch_lock_key(request.batch_id));
    IF measure.batch_revision(request.tenant_id, request.batch_id) IS DISTINCT FROM p_revision THEN
        RETURN 'moved';
    END IF;
    INSERT INTO measure.aggregate_read_context VALUES (pg_backend_pid(), txid_current(), request.tenant_id,
        request.program_id, request.roster_version_id, request.batch_id, request.run_id) ON CONFLICT DO NOTHING;
    SELECT b.destination, b.destination_digest INTO target, digest FROM "import".import_batch b
    WHERE (b.tenant_id, b.id, b.state) = (request.tenant_id, request.batch_id, 'committed');
    DELETE FROM measure.aggregate_read_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
    pinned := jsonb_build_object(
        'scope', target->'scope', 'source', jsonb_build_object('batch', request.batch_id, 'destination_sha256', digest),
        'versions', jsonb_build_object('roster', request.roster_version_id, 'definitions', target->'versions',
                                       'instrument', target#>'{versions,instruments}')
            || CASE WHEN target->>'measurement_mode' = 'raw_units'
                    THEN jsonb_build_object('source_contract', 'raw-units/1') ELSE '{}' END);
    IF target IS NULL OR p_run->>'id' IS DISTINCT FROM request.run_id::text
       OR encode(sha256(convert_to(p_run->>'snapshot_payload', 'UTF8')), 'hex') IS DISTINCT FROM p_run->>'manifest_sha256'
       OR (SELECT count(*) FROM jsonb_array_elements((p_run->>'snapshot_payload')::jsonb->1) pair
           WHERE pinned ? (pair->>0) AND pair->1 = measure.manifest_value(pinned->(pair->>0))) <> 3 THEN
        RAISE EXCEPTION 'Calculated run does not match its request' USING ERRCODE = '22023';
    END IF;
    INSERT INTO measure.calculation_run (tenant_id, program_id, cohort_id, group_id, roster_version_id, id,
        batch_id, input_manifest_sha256, snapshot_payload, result_payload, finished_at)
    VALUES (request.tenant_id, request.program_id, request.cohort_id, request.group_id, request.roster_version_id,
        request.run_id, request.batch_id, p_run->>'manifest_sha256', p_run->>'snapshot_payload',
        p_run->>'result_payload', clock_timestamp());
    INSERT INTO measure.run_observation_version
    SELECT DISTINCT ON (v.row_locator) v.tenant_id, request.run_id, v.id FROM measure.observation_version v
    WHERE (v.tenant_id, v.batch_id) = (request.tenant_id, request.batch_id)
    ORDER BY v.row_locator, v.obs_version DESC;
    PERFORM measure.lineage_audit(request.tenant_id, request.actor_id, request.actor_role, 'calc.run_succeeded',
                                  request.run_id, request.id::text, 'requested');
    PERFORM app.complete_job(request.job_id);
    RETURN 'saved';
END $$;

-- The reaper finally closed a run job. The officer may request the run again.
CREATE FUNCTION measure.run_closed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE request measure.run_request;
BEGIN
    IF session_user <> 'qisha_dispatcher' OR NOT f05_03_private.job_closed_here(NEW.tenant_id, NEW.id) THEN
        RAISE EXCEPTION 'Only the dispatcher closes a job' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO STRICT request FROM measure.run_request r
    WHERE (r.tenant_id, r.job_id, r.outcome) = (NEW.tenant_id, NEW.id, 'requested');
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   action, outcome, reason_code, reference)
    VALUES (NEW.tenant_id, gen_random_uuid()::text, clock_timestamp(), 'calc.run_failed', request.actor_id::text,
            request.actor_role, 'R13', 'calc.run_failed', 'failed', NEW.last_error_code, request.id::text);
    RETURN NULL;
END $$;
CREATE TRIGGER run_closed AFTER UPDATE ON core.job FOR EACH ROW
    WHEN (NEW.type = 'calc.run' AND NEW.state IS DISTINCT FROM OLD.state AND NEW.state IN ('failed', 'dead', 'cancelled'))
    EXECUTE FUNCTION measure.run_closed();

REVOKE ALL ON FUNCTION measure.run_refused(jsonb, text, text, text), measure.approved_definitions(uuid, jsonb, jsonb),
    measure.run_execution(measure.run_request), measure.run_requesters(uuid, uuid), measure.batch_versions(jsonb),
    measure.leased_run(),
    measure.batch_revision(uuid, uuid), measure.manifest_value(jsonb), measure.run_closed(),
    app.m06_request_run(text, text, text, text, uuid, uuid, uuid, jsonb), app.m06_run_operation(text, uuid),
    app.m06_run_inputs(), app.m06_finish_run(bigint, jsonb) FROM PUBLIC, qisha_app;
GRANT EXECUTE ON FUNCTION app.m06_request_run(text, text, text, text, uuid, uuid, uuid, jsonb),
    app.m06_run_operation(text, uuid) TO qisha_app;
GRANT EXECUTE ON FUNCTION app.m06_run_inputs(), app.m06_finish_run(bigint, jsonb) TO qisha_worker;
RESET ROLE;
