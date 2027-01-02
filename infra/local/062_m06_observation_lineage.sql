-- PR51: observation versions, run succession and the calc.recompute_stale job (W04-05 sections 10 and 14).
-- Disposable profile only. Requires 045_m06_aggregate_read_stale_recheck.sql and 055_m00_job_dispatch.sql.
--
-- measurement.observation is version 1 of an observation and never changes. An approved correction
-- appends the next version, so the original and every earlier version stay readable.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

CREATE TABLE measure.observation_version (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    batch_id uuid NOT NULL,
    row_locator integer NOT NULL,
    source_record_id uuid NOT NULL,
    obs_version integer NOT NULL CHECK (obs_version >= 2),
    supersedes_id uuid,
    revision bigint NOT NULL CHECK (revision > 0),
    correction_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    skill_version_id uuid,
    cells jsonb NOT NULL CHECK (jsonb_typeof(cells) = 'object'),
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, batch_id, row_locator, obs_version),
    UNIQUE (tenant_id, batch_id, revision),
    UNIQUE (tenant_id, correction_id),
    UNIQUE (tenant_id, supersedes_id),
    CHECK ((supersedes_id IS NULL) = (obs_version = 2)),
    FOREIGN KEY (tenant_id, batch_id, row_locator)
        REFERENCES measurement.observation (tenant_id, batch_id, row_locator),
    FOREIGN KEY (tenant_id, supersedes_id) REFERENCES measure.observation_version (tenant_id, id)
);
COMMENT ON COLUMN measure.observation_version.supersedes_id IS
    'NULL for version 2, which supersedes the imported observation of the same batch and row.';
COMMENT ON COLUMN measure.observation_version.revision IS 'Order of the corrections of one batch.';
CREATE INDEX observation_version_trainee_idx ON measure.observation_version (tenant_id, trainee_id);

CREATE TABLE measure.recompute_request (
    tenant_id uuid NOT NULL,
    job_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    revision bigint NOT NULL,
    requested_by uuid NOT NULL,
    requested_role text NOT NULL,
    round integer NOT NULL DEFAULT 1 CHECK (round BETWEEN 1 AND 3),
    PRIMARY KEY (tenant_id, job_id),
    FOREIGN KEY (tenant_id, job_id) REFERENCES core.job,
    FOREIGN KEY (tenant_id, batch_id, revision) REFERENCES measure.observation_version (tenant_id, batch_id, revision)
);

COMMENT ON COLUMN measure.recompute_request.round IS
    'Interpretation: W04-05 section 10 bounds the attempts of one job. A dead job leaves stale results behind, '
    'so at most two later jobs replace it; after the third, a correction or an operator starts the next one.';

-- One successor for each superseded run. The old run and its stale mark stay as they are.
CREATE TABLE measure.run_successor (
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    successor_id uuid NOT NULL,
    job_id uuid NOT NULL,
    revision bigint NOT NULL,
    metrics_differ boolean NOT NULL,
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, run_id),
    UNIQUE (tenant_id, successor_id),
    CHECK (run_id <> successor_id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run (tenant_id, id),
    FOREIGN KEY (tenant_id, successor_id) REFERENCES measure.calculation_run (tenant_id, id),
    FOREIGN KEY (tenant_id, job_id) REFERENCES measure.recompute_request (tenant_id, job_id)
);

CREATE TABLE measure.run_observation_version (
    tenant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    observation_version_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, run_id, observation_version_id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run (tenant_id, id),
    FOREIGN KEY (tenant_id, observation_version_id) REFERENCES measure.observation_version (tenant_id, id)
);

-- No command may empty these tables. A superuser could drop this trigger anyway, and resetting a
-- disposable database empties their parent tables with CASCADE, so only a superuser passes.
CREATE FUNCTION measure.reject_truncate() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) THEN
        RAISE EXCEPTION 'Measurement history is append-only' USING ERRCODE = '42501';
    END IF;
    RETURN NULL;
END $$;
DO $$
DECLARE made regclass;
BEGIN
    FOREACH made IN ARRAY ARRAY['measure.observation_version', 'measure.recompute_request',
                                'measure.run_successor', 'measure.run_observation_version']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', made);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', made);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())', made);
        EXECUTE format('CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION measure.reject_history_change()', made);
        EXECUTE format('CREATE TRIGGER immutable_history_all BEFORE TRUNCATE ON %s
            FOR EACH STATEMENT EXECUTE FUNCTION measure.reject_truncate()', made);
        EXECUTE format('REVOKE ALL ON %s FROM PUBLIC, qisha_app, qisha_worker', made);
    END LOOP;
END $$;

-- The application login may still enqueue only its own import jobs. The worker reads the type of
-- the one job that it holds, to choose the handler.
ALTER TABLE core.job DROP CONSTRAINT job_type_check,
    ADD CONSTRAINT job_type_check CHECK (type IN ('import.validate', 'import.commit', 'calc.recompute_stale'));
ALTER POLICY enqueue_import ON core.job WITH CHECK (
    tenant_id = app.current_tenant() AND app.import_actor() IS NOT NULL AND state = 'ready'
    AND type IS NOT NULL AND type IN ('import.validate', 'import.commit'));
GRANT SELECT (type) ON core.job TO qisha_worker;

-- One lock for the corrections, the recomputation and the first runs of a batch. A run that is
-- being saved holds it shared (m06/snapshot.py), so no run can miss a correction.
CREATE FUNCTION measure.batch_lock_key(p_batch uuid) RETURNS bigint
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT hashtextextended(p_batch::text, 62)
$$;

CREATE FUNCTION measure.lineage_audit(
    t uuid, p_actor uuid, p_role text, p_event text, p_run uuid, p_reference text, p_reason text
) RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   resource_id, action, outcome, reason_code, reference)
    VALUES (t, gen_random_uuid()::text, clock_timestamp(), p_event, p_actor::text, p_role, 'R13', p_run::text,
            p_event, 'succeeded', p_reason, p_reference)
$$;

-- The M06 part of an approval, inside the approver's transaction. p_base is the version that the
-- request was made against. NULL means that another correction came first; nothing is written then.
CREATE FUNCTION measure.apply_correction(
    t uuid, p_batch uuid, p_row integer, p_source uuid, p_correction uuid, p_base integer, p_cells jsonb,
    p_trainee uuid, p_skill uuid, p_actor uuid, p_role text
) RETURNS jsonb LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE head measure.observation_version; next_revision bigint; dependent record; stale uuid[] := '{}'; job uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(measure.batch_lock_key(p_batch));
    SELECT * INTO head FROM measure.observation_version v
    WHERE (v.tenant_id, v.batch_id, v.row_locator) = (t, p_batch, p_row) ORDER BY v.obs_version DESC LIMIT 1;
    IF coalesce(head.obs_version, 1) <> p_base THEN
        RETURN NULL;
    END IF;
    SELECT coalesce(max(v.revision), 0) + 1 INTO next_revision FROM measure.observation_version v
    WHERE (v.tenant_id, v.batch_id) = (t, p_batch);
    INSERT INTO measure.observation_version (tenant_id, batch_id, row_locator, source_record_id, obs_version,
        supersedes_id, revision, correction_id, trainee_id, skill_version_id, cells, recorded_at)
    VALUES (t, p_batch, p_row, p_source, p_base + 1, head.id, next_revision, p_correction, p_trainee, p_skill,
            p_cells, clock_timestamp());
    FOR dependent IN
        SELECT r.id, r.cohort_id FROM measure.calculation_run r
        WHERE (r.tenant_id, r.batch_id) = (t, p_batch) AND NOT EXISTS (
            SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id, e.run_id) = (r.tenant_id, r.id))
        ORDER BY r.id FOR UPDATE
    LOOP
        INSERT INTO measure.result_status_event (tenant_id, run_id, state) VALUES (t, dependent.id, 'stale');
        PERFORM measure.lineage_audit(t, p_actor, p_role, 'calc.marked_stale', dependent.id,
                                      p_correction::text, 'source_corrected');
        stale := stale || dependent.id;
    END LOOP;
    INSERT INTO core.job (tenant_id, id, cohort_id, type)
    SELECT t, gen_random_uuid(), r.cohort_id, 'calc.recompute_stale' FROM measure.calculation_run r
    WHERE (r.tenant_id, r.batch_id) = (t, p_batch) LIMIT 1 RETURNING id INTO job;
    IF job IS NOT NULL THEN
        INSERT INTO measure.recompute_request VALUES (t, job, p_batch, next_revision, p_actor, p_role);
    END IF;
    RETURN jsonb_build_object('stale_run_ids', to_jsonb(stale), 'job_id', job);
END $$;

-- Committed rows as they stand now, for a caller that opened the batch in the exact-transaction
-- read context. An earlier version is never returned.
CREATE FUNCTION measure.current_rows(t uuid, p_batch uuid) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT coalesce(jsonb_agg(jsonb_build_object('id', sr.id::text, 'row_locator', sr.row_locator,
               'cells', coalesce(latest.cells, sr.cells)) ORDER BY sr.row_locator), '[]'::jsonb)
    FROM "import".import_batch b
    JOIN "import".source_record sr ON (sr.tenant_id, sr.batch_id) = (b.tenant_id, b.id)
    JOIN measurement.observation o
      ON (o.tenant_id, o.batch_id, o.row_locator) = (sr.tenant_id, sr.batch_id, sr.row_locator)
    LEFT JOIN LATERAL (
        SELECT v.cells FROM measure.observation_version v
        WHERE (v.tenant_id, v.batch_id, v.row_locator) = (sr.tenant_id, sr.batch_id, sr.row_locator)
        ORDER BY v.obs_version DESC LIMIT 1) latest ON true
    WHERE (b.tenant_id, b.id) = (t, p_batch) AND o.status = 'accepted'
      AND b.validation->'result'->'fates'->>(sr.row_locator - 1) = 'accepted'
$$;

-- The recompute request of the job that this worker transaction has bound.
CREATE FUNCTION measure.leased_recompute() RETURNS measure.recompute_request
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE request measure.recompute_request;
BEGIN
    IF session_user <> 'qisha_worker' THEN
        RAISE EXCEPTION 'Recomputation unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT r.* INTO request FROM app.current_worker_target() target
    JOIN core.job j ON (j.tenant_id, j.id, j.type) = (target.tenant_id, target.job_id, 'calc.recompute_stale')
    JOIN measure.recompute_request r ON (r.tenant_id, r.job_id) = (j.tenant_id, j.id);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Recomputation unavailable' USING ERRCODE = '42501';
    END IF;
    RETURN request;
END $$;

-- Every stale run of the batch that nothing has superseded yet, oldest first.
CREATE FUNCTION measure.open_runs(t uuid, p_batch uuid) RETURNS SETOF measure.calculation_run
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT r.* FROM measure.calculation_run r
    WHERE (r.tenant_id, r.batch_id) = (t, p_batch)
      AND EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id, e.run_id) = (r.tenant_id, r.id))
      AND NOT EXISTS (SELECT 1 FROM measure.run_successor s WHERE (s.tenant_id, s.run_id) = (r.tenant_id, r.id))
    ORDER BY r.finished_at, r.id
$$;

-- How long a replacement job waits, so that a short outage does not use up every round.
CREATE FUNCTION measure.recompute_retry_delay(p_round integer) RETURNS interval
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT interval '15 minutes' * power(4, p_round - 1)
$$;

-- The reaper finally closed a recompute job. The runs stay stale and nothing old is shown, so the
-- failure is audited. A job that only lost its leases gets one bounded replacement; an error that
-- would repeat gets none. The dispatcher logs the outcome (qisha.job.dead, qisha.job.failed).
CREATE FUNCTION measure.recompute_closed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE request measure.recompute_request; retry uuid := gen_random_uuid();
BEGIN
    IF session_user <> 'qisha_dispatcher' OR NOT f05_03_private.job_closed_here(NEW.tenant_id, NEW.id) THEN
        RAISE EXCEPTION 'Only the dispatcher closes a job' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO STRICT request FROM measure.recompute_request r
    WHERE (r.tenant_id, r.job_id) = (NEW.tenant_id, NEW.id);
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   action, outcome, reason_code, reference)
    VALUES (NEW.tenant_id, gen_random_uuid()::text, clock_timestamp(), 'calc.run_failed',
            request.requested_by::text, request.requested_role, 'R13', 'calc.run_failed', 'failed',
            NEW.last_error_code, request.job_id::text);
    IF NEW.state = 'dead' AND request.round < 3 THEN
        INSERT INTO core.job (tenant_id, id, cohort_id, type, run_after)
        VALUES (NEW.tenant_id, retry, NEW.cohort_id, 'calc.recompute_stale',
                clock_timestamp() + measure.recompute_retry_delay(request.round));
        INSERT INTO measure.recompute_request (tenant_id, job_id, batch_id, revision, requested_by, requested_role, round)
        VALUES (request.tenant_id, retry, request.batch_id, request.revision, request.requested_by,
                request.requested_role, request.round + 1);
        INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                       action, outcome, reason_code, reference)
        VALUES (NEW.tenant_id, gen_random_uuid()::text, clock_timestamp(), 'calc.run_requested',
                request.requested_by::text, request.requested_role, 'R13', 'calc.run_requested', 'succeeded',
                'recompute_retry', retry::text);
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER recompute_closed AFTER UPDATE ON core.job FOR EACH ROW
    WHEN (NEW.type = 'calc.recompute_stale' AND NEW.state IS DISTINCT FROM OLD.state
          AND NEW.state IN ('failed', 'dead', 'cancelled'))
    EXECUTE FUNCTION measure.recompute_closed();
-- No session is bound here, so these rows open only in that trigger, for a job closed in it.
CREATE POLICY closed_job_read ON measure.recompute_request FOR SELECT TO qisha_f05_03_owner
    USING (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher'
        AND f05_03_private.job_closed_here(tenant_id, job_id));
CREATE POLICY closed_job_retry ON measure.recompute_request FOR INSERT TO qisha_f05_03_owner
    WITH CHECK (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher' AND round > 1
        AND f05_03_private.job_closed_here(tenant_id, NULL));
CREATE POLICY closed_recompute_audit ON audit.audit_event FOR INSERT TO qisha_f05_03_owner
    WITH CHECK (pg_trigger_depth() > 0 AND session_user = 'qisha_dispatcher' AND resource_type = 'R13'
        AND event_type IN ('calc.run_failed', 'calc.run_requested')
        AND f05_03_private.job_closed_here(tenant_id, NULL));

-- The worker's input. The approval is the authority for this job, so no session is needed here.
CREATE FUNCTION app.m06_recompute_inputs() RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE request measure.recompute_request := measure.leased_recompute(); answer jsonb;
BEGIN
    DELETE FROM measure.aggregate_read_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
    INSERT INTO measure.aggregate_read_context
    SELECT pg_backend_pid(), txid_current(), r.tenant_id, r.program_id, r.roster_version_id, r.batch_id, r.id
    FROM measure.calculation_run r WHERE (r.tenant_id, r.batch_id) = (request.tenant_id, request.batch_id);
    SELECT jsonb_build_object(
        'revision', (SELECT max(v.revision) FROM measure.observation_version v
                     WHERE (v.tenant_id, v.batch_id) = (request.tenant_id, request.batch_id)),
        'corrected', (SELECT jsonb_agg(DISTINCT v.source_record_id::text) FROM measure.observation_version v
                      WHERE (v.tenant_id, v.batch_id) = (request.tenant_id, request.batch_id)),
        'validation', b.destination->'validation',
        'rows', measure.current_rows(request.tenant_id, request.batch_id),
        'runs', coalesce((SELECT jsonb_agg(jsonb_build_object('id', r.id::text, 'snapshot_payload', r.snapshot_payload,
                    'result_payload', r.result_payload, 'manifest_sha256', r.input_manifest_sha256))
                 FROM measure.open_runs(request.tenant_id, request.batch_id) r), '[]'::jsonb)) INTO answer
    FROM "import".import_batch b
    WHERE (b.tenant_id, b.id, b.state) = (request.tenant_id, request.batch_id, 'committed');
    DELETE FROM measure.aggregate_read_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
    IF answer IS NULL THEN
        RAISE EXCEPTION 'Recomputation source unavailable' USING ERRCODE = '22023';
    END IF;
    RETURN answer;
END $$;

-- A manifest without its observations: scope, source, versions, roster, target and engine.
CREATE FUNCTION measure.pinned_inputs(payload text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_agg(pair ORDER BY pair->>0) FROM jsonb_array_elements(payload::jsonb->1) pair
    WHERE pair->>0 <> 'observations'
$$;

-- Save the recomputed runs, link them, audit and complete the job, all in the worker's transaction.
-- Its commit still needs the live lease. A result computed from an older revision is dropped: the
-- correction that moved the revision has its own job.
CREATE FUNCTION app.m06_finish_recompute(p_revision bigint, p_runs jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE request measure.recompute_request := measure.leased_recompute(); old measure.calculation_run; made jsonb;
        latest bigint; count integer := 0; successor uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(measure.batch_lock_key(request.batch_id));
    SELECT max(v.revision) INTO latest FROM measure.observation_version v
    WHERE (v.tenant_id, v.batch_id) = (request.tenant_id, request.batch_id);
    IF latest IS DISTINCT FROM p_revision THEN
        PERFORM app.complete_job(request.job_id);
        RETURN 'superseded';
    END IF;
    FOR old IN SELECT * FROM measure.open_runs(request.tenant_id, request.batch_id) LOOP
        SELECT value INTO made FROM jsonb_array_elements(p_runs) WHERE value->>'run_id' = old.id::text;
        IF made IS NULL
           OR encode(sha256(convert_to(made->>'snapshot_payload', 'UTF8')), 'hex')
              IS DISTINCT FROM made->>'manifest_sha256'
           OR measure.pinned_inputs(made->>'snapshot_payload')
              IS DISTINCT FROM measure.pinned_inputs(old.snapshot_payload)
           OR jsonb_typeof(made->'metrics_differ') IS DISTINCT FROM 'boolean' THEN
            RAISE EXCEPTION 'Recomputed run does not match its predecessor' USING ERRCODE = '22023';
        END IF;
        successor := (made->>'id')::uuid;
        INSERT INTO measure.calculation_run (tenant_id, program_id, cohort_id, group_id, roster_version_id, id,
            batch_id, input_manifest_sha256, snapshot_payload, result_payload, finished_at)
        VALUES (old.tenant_id, old.program_id, old.cohort_id, old.group_id, old.roster_version_id, successor,
            old.batch_id, made->>'manifest_sha256', made->>'snapshot_payload', made->>'result_payload',
            clock_timestamp());
        INSERT INTO measure.run_successor VALUES (old.tenant_id, old.id, successor, request.job_id, p_revision,
            (made->>'metrics_differ')::boolean, clock_timestamp());
        INSERT INTO measure.run_observation_version
        SELECT DISTINCT ON (v.row_locator) v.tenant_id, successor, v.id FROM measure.observation_version v
        WHERE (v.tenant_id, v.batch_id) = (request.tenant_id, request.batch_id)
        ORDER BY v.row_locator, v.obs_version DESC;
        PERFORM measure.lineage_audit(old.tenant_id, request.requested_by, request.requested_role,
            'calc.run_succeeded', successor, old.id::text, 'recomputed_after_correction');
        count := count + 1;
    END LOOP;
    IF count <> jsonb_array_length(p_runs) THEN
        RAISE EXCEPTION 'Recomputed run does not match its predecessor' USING ERRCODE = '22023';
    END IF;
    PERFORM app.complete_job(request.job_id);
    RETURN 'recomputed';
END $$;

-- Successor of app.m06_read_aggregate_inputs from 045. The one change: the source rows are the current
-- observation versions, so a run recomputed after a correction is verified against its real input.
CREATE OR REPLACE FUNCTION app.m06_read_aggregate_inputs(proof text, requests jsonb)
RETURNS TABLE (run_id uuid, snapshot_payload text, result_payload text,
              manifest_sha256 text, eligible_ids uuid[], destination jsonb,
              batch_id uuid, destination_sha256 text, source_rows jsonb, definition_payloads jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; item jsonb; assignment_id uuid; expected_duty text;
DECLARE held_assignments uuid[] := ARRAY[]::uuid[]; initial_role text; idx integer := 0;
BEGIN
 PERFORM measure.authorize_aggregate_scopes(proof,requests);
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 DELETE FROM measure.aggregate_read_context c WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current();
 INSERT INTO measure.aggregate_read_context
 SELECT pg_backend_pid(),txid_current(),r.tenant_id,r.program_id,r.roster_version_id,r.batch_id,r.id
 FROM jsonb_array_elements(requests) q
 JOIN measure.calculation_run r ON r.tenant_id=(q.value->>'tenant_id')::uuid
   AND r.program_id=(q.value->>'program_id')::uuid AND r.cohort_id=(q.value->>'cohort_id')::uuid
   AND r.group_id=(q.value->>'group_id')::uuid AND r.roster_version_id=(q.value->>'roster_version_id')::uuid
   AND r.id=(q.value->>'run_id')::uuid
 ON CONFLICT DO NOTHING;
 FOR item IN SELECT value FROM jsonb_array_elements(requests) LOOP
  -- Wait for any concurrent stale marker in its own statement, so that the
  -- staleness predicate below is evaluated on a snapshot taken after it.
  PERFORM 1 FROM measure.calculation_run r
   WHERE r.tenant_id=(item->>'tenant_id')::uuid AND r.program_id=(item->>'program_id')::uuid
    AND r.cohort_id=(item->>'cohort_id')::uuid AND r.group_id=(item->>'group_id')::uuid
    AND r.roster_version_id=(item->>'roster_version_id')::uuid AND r.id=(item->>'run_id')::uuid
   FOR SHARE;
  RETURN QUERY SELECT r.id,r.snapshot_payload,r.result_payload,r.input_manifest_sha256,
      ARRAY(SELECT m.trainee_id FROM core.roster_membership m
            WHERE m.tenant_id=r.tenant_id AND m.program_id=r.program_id
              AND m.roster_id=r.roster_version_id AND m.eligible ORDER BY m.trainee_id),
      b.destination,b.id,b.destination_digest,
      measure.current_rows(b.tenant_id,b.id),
      coalesce((SELECT jsonb_object_agg(v.key,jsonb_build_object('id',d.id,'sha256',d.content_sha256,
          'content',d.content_canonical,'kind',d.kind,'drafted_by',d.drafted_by,'approved_by',d.approved_by,
          'approval_time',e.occurred_at))
        FROM jsonb_each(b.destination->'versions') v
        JOIN defs.skill_version d ON d.tenant_id=r.tenant_id AND d.id=(v.value->>'id')::uuid
          AND d.content_sha256=v.value->>'sha256' AND d.status IN ('approved','retired')
          AND d.program_id=r.program_id AND d.cohort_id=r.cohort_id
          AND (d.group_id IS NULL OR d.group_id=r.group_id)
        JOIN defs.definition_approval a ON (a.tenant_id,a.artifact_id,a.content_sha256)=(d.tenant_id,d.id,d.content_sha256)
          AND a.drafted_by=d.drafted_by AND a.approved_by=d.approved_by AND a.drafted_by<>a.approved_by
        JOIN audit.audit_event e ON (e.tenant_id,e.id)=(a.tenant_id,a.audit_ref) AND e.outcome='succeeded'), '{}'::jsonb)
   FROM measure.calculation_run r
   JOIN core.roster_version roster ON (roster.tenant_id,roster.program_id,roster.cohort_id,roster.group_id,roster.id)
       =(r.tenant_id,r.program_id,r.cohort_id,r.group_id,r.roster_version_id)
   JOIN "import".import_batch b ON (b.tenant_id,b.program_id,b.cohort_id,b.id)
       =(r.tenant_id,r.program_id,r.cohort_id,r.batch_id)
   WHERE r.tenant_id=(item->>'tenant_id')::uuid AND r.program_id=(item->>'program_id')::uuid
    AND r.cohort_id=(item->>'cohort_id')::uuid AND r.group_id=(item->>'group_id')::uuid
    AND r.roster_version_id=(item->>'roster_version_id')::uuid AND r.id=(item->>'run_id')::uuid
    AND roster.frozen_at IS NOT NULL AND b.state='committed'
    AND b.destination_digest=b.validation->'snapshot'->>'destination_digest'
    AND b.destination->'scope'->>'tenant_id'=r.tenant_id::text
    AND b.destination->'scope'->>'program_id'=r.program_id::text
    AND b.destination->'scope'->>'cohort_id'=r.cohort_id::text
    AND b.destination->'scope'->>'group_id'=r.group_id::text
    AND b.destination->'scope'->>'roster_version_id'=r.roster_version_id::text
    AND NOT EXISTS(SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id))
    FOR SHARE OF r;
 END LOOP;
 PERFORM measure.authorize_aggregate_scopes(proof,requests);
 DELETE FROM measure.aggregate_read_context c WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current();
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
     resource_type,action,outcome,policy_version)
 VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'measurement.aggregate_access',
     actor.user_id::text,actor.active_role,'R13','R','permitted','qisha-access-matrix-1.0.0');
EXCEPTION WHEN insufficient_privilege OR invalid_text_representation OR invalid_parameter_value THEN
 -- The failed authorization subtransaction rolls back. Persist a sanitized
 -- denial without a resource identifier, then return a private sentinel.
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF FOUND THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,action,outcome,reason_code,policy_version)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'measurement.aggregate_access',
      actor.user_id::text,actor.active_role,'R13','R','denied','aggregate_unavailable',
      'qisha-access-matrix-1.0.0');
 END IF;
 RETURN QUERY SELECT NULL::uuid,NULL::text,NULL::text,NULL::text,NULL::uuid[],
                     NULL::jsonb,NULL::uuid,NULL::text,NULL::jsonb,NULL::jsonb;
END $$;


REVOKE ALL ON FUNCTION measure.batch_lock_key(uuid), measure.lineage_audit(uuid, uuid, text, text, uuid, text, text),
    measure.apply_correction(uuid, uuid, integer, uuid, uuid, integer, jsonb, uuid, uuid, uuid, text),
    measure.current_rows(uuid, uuid), measure.leased_recompute(), measure.open_runs(uuid, uuid),
    measure.pinned_inputs(text), measure.recompute_retry_delay(integer), measure.recompute_closed(), measure.reject_truncate(),
    app.m06_recompute_inputs(), app.m06_finish_recompute(bigint, jsonb)
    FROM PUBLIC, qisha_app;
GRANT EXECUTE ON FUNCTION app.m06_recompute_inputs(), app.m06_finish_recompute(bigint, jsonb) TO qisha_worker;
RESET ROLE;
