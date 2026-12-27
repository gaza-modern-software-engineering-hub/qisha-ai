-- Guarded C-16/C-17 follow-up commands for the disposable profile.
-- Requires 022, 024 to 027 and 030. No application role gains access.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

-- One follow-up per action and indicator (BR-075). The key covers the exact
-- versions, as resolved from the baseline, so omitting one is not another indicator.
-- Nothing could write this table before, so it has no rows.
ALTER TABLE decision.follow_up
    DROP CONSTRAINT follow_up_tenant_id_action_id_key,
    ADD COLUMN metric_code text NOT NULL CHECK (length(btrim(metric_code)) > 0),
    ADD COLUMN instrument_version text NOT NULL CHECK (length(btrim(instrument_version)) > 0),
    ADD COLUMN skill_version text CHECK (length(btrim(skill_version)) > 0),
    ADD COLUMN target_version text CHECK (length(btrim(target_version)) > 0),
    ADD COLUMN indicator_key text NOT NULL GENERATED ALWAYS AS (
        metric_code || '|' || instrument_version || '|' || coalesce(skill_version, '')
        || '|' || coalesce(target_version, '')) STORED,
    ADD COLUMN window_start date NOT NULL CHECK (isfinite(window_start)),
    ADD COLUMN window_end date NOT NULL CHECK (isfinite(window_end)),
    ADD CHECK (window_end >= window_start),
    ADD CHECK ((declared_at AT TIME ZONE 'UTC')::date < window_start),
    ADD UNIQUE (tenant_id, action_id, indicator_key);

CREATE TABLE decision.follow_up_command (
    tenant_id uuid NOT NULL,
    follow_up_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    idempotency_key text NOT NULL CHECK (idempotency_key ~ '^[!-~]{1,255}$'),
    request_sha256 text NOT NULL CHECK (request_sha256 ~ '^[a-f0-9]{64}$'),
    recommendation_id text NOT NULL,
    review_cycle integer NOT NULL,
    baseline_manifest_sha256 text NOT NULL CHECK (baseline_manifest_sha256 ~ '^[a-f0-9]{64}$'),
    baseline_definitions jsonb NOT NULL CHECK (jsonb_typeof(baseline_definitions) = 'object'),
    audit_event_id text NOT NULL,
    PRIMARY KEY (tenant_id, follow_up_id),
    UNIQUE (tenant_id, actor_id, idempotency_key),
    UNIQUE (tenant_id, audit_event_id),
    FOREIGN KEY (tenant_id, follow_up_id) REFERENCES decision.follow_up DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (tenant_id, recommendation_id, review_cycle) REFERENCES decision.review_cycle,
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account,
    FOREIGN KEY (tenant_id, audit_event_id) REFERENCES audit.audit_event
);

-- An absence keeps the exact approved catalogue binding that gave its code a
-- meaning: QISHA-CR-S2-BL-010-001 v1.3.6. A measured outcome has no catalogue.
CREATE TABLE decision.follow_up_outcome_command (
    tenant_id uuid NOT NULL,
    follow_up_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    audit_event_id text NOT NULL,
    absence_reason_code text
        CHECK (absence_reason_code IN ('no_measurement', 'cohort_unavailable', 'instrument_unavailable')),
    catalogue_id text,
    catalogue_version text,
    catalogue_decision text,
    catalogue_baseline text,
    catalogue_sha256 text,
    -- What M06 proved about a measured outcome: its versions and assessment times.
    outcome_definitions jsonb CHECK (jsonb_typeof(outcome_definitions) = 'object'),
    measured_from timestamptz CHECK (isfinite(measured_from)),
    measured_to timestamptz CHECK (isfinite(measured_to)),
    CHECK ((absence_reason_code IS NULL) = (outcome_definitions IS NOT NULL)),
    CHECK ((measured_from IS NULL) = (measured_to IS NULL) AND measured_from <= measured_to),
    CHECK (outcome_definitions IS NOT NULL OR measured_from IS NULL),
    PRIMARY KEY (tenant_id, follow_up_id),
    UNIQUE (tenant_id, audit_event_id),
    FOREIGN KEY (tenant_id, follow_up_id) REFERENCES decision.follow_up_outcome DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account,
    FOREIGN KEY (tenant_id, audit_event_id) REFERENCES audit.audit_event,
    CHECK (CASE WHEN absence_reason_code IS NULL
        THEN num_nonnulls(catalogue_id, catalogue_version, catalogue_decision, catalogue_baseline,
                          catalogue_sha256) = 0
        ELSE (catalogue_id, catalogue_version, catalogue_decision, catalogue_baseline, catalogue_sha256)
            IS NOT DISTINCT FROM ('m15.followup_absence', '1.2.0', 'PR43-PO-functional-approval', 'M15 1.1.0',
                '9d28a4d04f6ce5cdaa9734fa00d29548291e15dcf66340591de53946a5f08cf7')
        END)
);

DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY['decision.follow_up_command',
                                    'decision.follow_up_outcome_command']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())', relation);
        EXECUTE format('REVOKE ALL ON TABLE %s FROM PUBLIC, qisha_app', relation);
        EXECUTE format('CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change()', relation);
    END LOOP;
END $$;

-- Read one field of a typed manifest dictionary: ["dict", [[key, value], ...]].
CREATE FUNCTION measure.manifest_field(node jsonb, field text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT entry->1 FROM jsonb_array_elements(node->1) entry WHERE entry->>0 = field
$$;
REVOKE ALL ON FUNCTION measure.manifest_field(jsonb, text) FROM PUBLIC, qisha_app;

-- Derive from storage what M06 proves about a run: the versions that its import batch
-- pinned, the first and last assessment time of the post attempts it scored, and its
-- stored result. The rules are those of measured_span in m06/provenance.py: under
-- first_valid the earliest attempt counts, and one unknown time, or a weighted run,
-- makes both unknown. No row means that the manifest, the run and the batch disagree.
CREATE FUNCTION measure.follow_up_evidence(t uuid, p_run uuid)
RETURNS TABLE (definitions jsonb, measured_from timestamptz, measured_to timestamptz, result jsonb)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH stored AS MATERIALIZED (
        SELECT r.snapshot_payload::jsonb AS manifest, r.result_payload::jsonb AS outcome,
               b.destination->'versions' AS versions, b.destination_digest
        FROM measure.calculation_run r
        JOIN "import".import_batch b ON (b.tenant_id, b.id) = (r.tenant_id, r.batch_id)
        WHERE (r.tenant_id, r.id) = (t, p_run) AND b.state = 'committed'
          AND r.input_manifest_sha256 = encode(sha256(convert_to(r.snapshot_payload, 'UTF8')), 'hex')
    ), attempt AS (
        SELECT measure.manifest_field(o.value, 'member') AS member,
               measure.manifest_field(o.value, 'assessed_at') AS assessed
        FROM stored, jsonb_array_elements(measure.manifest_field(stored.manifest, 'observations')->1) o
        WHERE measure.manifest_field(stored.manifest, 'engine_version') <> '"S1-BL-026/4"'
          AND measure.manifest_field(o.value, 'occasion') = '"post"'
          AND measure.manifest_field(o.value, 'status') = '"accepted"'
          AND measure.manifest_field(o.value, 'score') <> 'null'
          AND (measure.manifest_field(stored.manifest, 'eligible')->1) @> measure.manifest_field(o.value, 'member')
    ), scored AS (
        SELECT min((assessed->>1)::timestamptz) AS first_at,
               bool_and(coalesce(assessed->>0 = 'datetime', false)) AS known
        FROM attempt GROUP BY member
    )
    SELECT (SELECT jsonb_object_agg(v.key, v.value) FROM jsonb_each(stored.versions) v
            WHERE v.key IN ('instruments', 'skills', 'targets')),
           (SELECT min(first_at) FROM scored HAVING bool_and(known)),
           (SELECT max(first_at) FROM scored HAVING bool_and(known)),
           stored.outcome
    FROM stored
    WHERE stored.versions = (
            SELECT jsonb_object_agg(d.value->>0, jsonb_build_object(
                'id', measure.manifest_field(d.value->1, 'id'), 'sha256', measure.manifest_field(d.value->1, 'sha256')))
            FROM jsonb_array_elements(measure.manifest_field(
                measure.manifest_field(stored.manifest, 'versions'), 'definitions')->1) d)
      AND measure.manifest_field(measure.manifest_field(stored.manifest, 'source'), 'destination_sha256')
          = to_jsonb(stored.destination_digest)
$$;
REVOKE ALL ON FUNCTION measure.follow_up_evidence(uuid, uuid) FROM PUBLIC, qisha_app;

-- Whether a stored result holds a value for a metric.
CREATE FUNCTION measure.result_has(result jsonb, metric text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(measure.manifest_field(result, metric) <> 'null', false)
$$;
REVOKE ALL ON FUNCTION measure.result_has(jsonb, text) FROM PUBLIC, qisha_app;

-- The command writes its audit and receipt first, in the same transaction.
-- Loop events stay blocked here. Locks follow C-06 and C-11: the recommendation,
-- then the run. No release history is read or locked under them.
CREATE OR REPLACE FUNCTION decision.reject_unbound_follow_up() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE bound boolean := false; expected text;
BEGIN
    IF TG_TABLE_NAME = 'follow_up' THEN
        PERFORM 1 FROM decision.recommendation r
        JOIN decision.follow_up_command command ON (command.tenant_id, command.recommendation_id) = (r.tenant_id, r.id)
        WHERE (command.tenant_id, command.follow_up_id) = (NEW.tenant_id, NEW.id)
        FOR UPDATE OF r;
        PERFORM 1 FROM measure.calculation_run run
        WHERE (run.tenant_id, run.id) = (NEW.tenant_id, NEW.baseline_run_id)
        FOR SHARE;
        SELECT true INTO bound
        FROM decision.follow_up_command command
        JOIN audit.audit_event event ON (event.tenant_id, event.id) = (command.tenant_id, command.audit_event_id)
        JOIN decision.corrective_action action ON (action.tenant_id, action.id) = (NEW.tenant_id, NEW.action_id)
        JOIN decision.corrective_action_command created
          ON (created.tenant_id, created.action_id) = (action.tenant_id, action.id)
        JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (NEW.tenant_id, NEW.baseline_run_id)
        WHERE (command.tenant_id, command.follow_up_id, command.actor_id) = (NEW.tenant_id, NEW.id, NEW.declared_by)
          AND (command.recommendation_id, command.review_cycle) = (action.recommendation_id, action.review_cycle)
          AND command.baseline_manifest_sha256 = run.input_manifest_sha256
          AND (run.program_id, run.cohort_id, run.group_id) = (action.program_id, action.cohort_id, action.group_id)
          AND (event.event_type, event.actor_id, event.actor_role, event.resource_type, event.resource_id,
               event.action, event.outcome, event.reference, event.occurred_at)
            = ('followup.declared', NEW.declared_by::text, 'MEOfficer', 'R19', NEW.id::text,
               'C', 'succeeded', NEW.action_id::text, NEW.declared_at)
          AND command.baseline_definitions = (
              SELECT evidence.definitions FROM measure.follow_up_evidence(run.tenant_id, run.id) evidence)
          -- The action already declared the window and the versions of its own indicator.
          -- A version that it left out is the one that its own run pinned.
          AND (NEW.metric_code <> action.metric_code
               OR (NEW.instrument_version = action.instrument_version
                   AND (action.skill_version IS NULL OR NEW.skill_version = action.skill_version)
                   AND (action.target_version IS NULL OR NEW.target_version = action.target_version)
                   AND command.baseline_definitions = (
                       SELECT evidence.definitions
                       FROM measure.follow_up_evidence(action.tenant_id, action.run_id) evidence)
                   AND (NEW.window_start, NEW.window_end) = (action.follow_up_start, action.follow_up_end)))
          AND (NEW.instrument_version, NEW.skill_version, NEW.target_version) IS NOT DISTINCT FROM (
              command.baseline_definitions->'instruments'->>'id', command.baseline_definitions->'skills'->>'id',
              command.baseline_definitions->'targets'->>'id')
          AND NOT EXISTS (
              SELECT 1 FROM measure.result_status_event state
              WHERE (state.tenant_id, state.run_id) = (run.tenant_id, run.id))
          AND NOT EXISTS (
              SELECT 1 FROM decision.review_cycle later
              WHERE (later.tenant_id, later.recommendation_id) = (action.tenant_id, action.recommendation_id)
                AND later.cycle > action.review_cycle)
          -- A cycle closes at most once. Its closing counted the follow-ups that existed then.
          AND NOT EXISTS (
              SELECT 1 FROM decision.decision_loop_event closed
              WHERE (closed.tenant_id, closed.recommendation_id, closed.review_cycle, closed.event)
                  = (action.tenant_id, action.recommendation_id, action.review_cycle, 'close'));
    ELSIF TG_TABLE_NAME = 'follow_up_outcome' THEN
        -- Wait for a concurrent stale marker, so that the check below sees it.
        PERFORM 1 FROM measure.calculation_run run
        WHERE (run.tenant_id, run.id) = (NEW.tenant_id, NEW.outcome_run_id)
        FOR SHARE;
        -- The label follows from the stored runs alone. It needs another run of the same
        -- versions, measured inside the window, and a value in both runs.
        IF NEW.outcome_run_id IS NOT NULL THEN
            SELECT CASE WHEN coalesce(
                       NEW.outcome_run_id <> declared.baseline_run_id
                       AND evidence.definitions = declaration.baseline_definitions
                       AND measure.result_has(evidence.result, declared.metric_code)
                       AND measure.result_has(base.result, declared.metric_code)
                       AND (evidence.measured_from AT TIME ZONE 'UTC')::date >= declared.window_start
                       AND (evidence.measured_to AT TIME ZONE 'UTC')::date <= declared.window_end, false)
                   THEN 'descriptive' ELSE 'inconclusive' END INTO expected
            FROM decision.follow_up declared
            JOIN decision.follow_up_command declaration
              ON (declaration.tenant_id, declaration.follow_up_id) = (declared.tenant_id, declared.id)
            JOIN decision.follow_up_outcome_command command
              ON (command.tenant_id, command.follow_up_id) = (declared.tenant_id, declared.id)
            CROSS JOIN LATERAL measure.follow_up_evidence(declared.tenant_id, NEW.outcome_run_id) evidence
            CROSS JOIN LATERAL measure.follow_up_evidence(declared.tenant_id, declared.baseline_run_id) base
            WHERE (declared.tenant_id, declared.id) = (NEW.tenant_id, NEW.follow_up_id)
              AND (command.outcome_definitions, command.measured_from, command.measured_to)
                  IS NOT DISTINCT FROM (evidence.definitions, evidence.measured_from, evidence.measured_to);
        ELSE
            expected := 'no_data';
        END IF;
        SELECT true INTO bound
        FROM decision.follow_up_outcome_command command
        JOIN audit.audit_event event ON (event.tenant_id, event.id) = (command.tenant_id, command.audit_event_id)
        JOIN decision.follow_up declared ON (declared.tenant_id, declared.id) = (NEW.tenant_id, NEW.follow_up_id)
        JOIN decision.follow_up_command declaration
          ON (declaration.tenant_id, declaration.follow_up_id) = (declared.tenant_id, declared.id)
        JOIN decision.corrective_action action
          ON (action.tenant_id, action.id) = (declared.tenant_id, declared.action_id)
        WHERE (command.tenant_id, command.follow_up_id, command.actor_id)
            = (NEW.tenant_id, NEW.follow_up_id, NEW.recorded_by)
          AND command.absence_reason_code IS NOT DISTINCT FROM NEW.absence_reason_code
          AND NEW.label = expected
          AND NEW.recorded_at >= declared.declared_at
          AND (event.event_type, event.actor_id, event.actor_role, event.resource_type, event.resource_id,
               event.action, event.outcome, event.reference, event.occurred_at)
            = ('followup.recorded', NEW.recorded_by::text, 'MEOfficer', 'R19', NEW.follow_up_id::text,
               'U', 'succeeded', NEW.follow_up_id::text, NEW.recorded_at)
          AND event.reason_code IS NOT DISTINCT FROM NEW.absence_reason_code
          AND event.versions = CASE WHEN NEW.absence_reason_code IS NULL THEN '{}'::text[]
              ELSE ARRAY[command.catalogue_id || ':' || command.catalogue_version, command.catalogue_decision,
                         command.catalogue_sha256] END
          AND (NEW.outcome_run_id IS NULL OR EXISTS (
              SELECT 1 FROM measure.calculation_run run
              WHERE (run.tenant_id, run.id, run.program_id, run.cohort_id, run.group_id)
                  = (NEW.tenant_id, NEW.outcome_run_id, action.program_id, action.cohort_id, action.group_id)
                AND NOT EXISTS (
                    SELECT 1 FROM measure.result_status_event state
                    WHERE (state.tenant_id, state.run_id) = (run.tenant_id, run.id))));
    END IF;
    IF bound IS NOT TRUE THEN
        RAISE EXCEPTION 'Authoritative follow-up command unavailable' USING ERRCODE = '42501';
    ELSIF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Follow-up requires read committed isolation' USING ERRCODE = '25000';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION decision.reject_unbound_follow_up() FROM PUBLIC, qisha_app;
RESET ROLE;
