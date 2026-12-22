-- Controlled disposable profile: narrowly authorized R13 aggregate inputs.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
SET ROLE qisha_f05_03_owner;
CREATE OR REPLACE FUNCTION defs.checked_definition_content(p_kind text, p_canonical text) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE content jsonb := p_canonical::jsonb;
DECLARE item jsonb;
DECLARE required text[];
DECLARE fields text[];
DECLARE id_pattern constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
BEGIN
    IF p_kind = 'skills' THEN
        RETURN defs.checked_skill_content(p_canonical);
    END IF;
    IF jsonb_typeof(content) IS DISTINCT FROM 'object' OR octet_length(p_canonical) > 131072 THEN
        RAISE EXCEPTION 'Invalid definition content' USING ERRCODE = '23514';
    END IF;
    CASE p_kind
        WHEN 'instruments' THEN
            required := CASE WHEN content ? 'raw_unit'
                THEN ARRAY['measurement_type', 'items', 'raw_unit']
                ELSE ARRAY['measurement_type', 'items', 'scale_l', 'scale_u'] END;
        WHEN 'skill-maps' THEN
            required := ARRAY['instrument_version_id', 'skill_version_id', 'items', 'coverage_threshold'];
        WHEN 'targets' THEN
            required := ARRAY['map_version_id', 'skill_version_id', 'instrument_version_id',
                              'value', 'valid_from', 'valid_until'];
        WHEN 'attempt-policies' THEN
            required := ARRAY['instrument_version_id', 'selection_rule'];
        ELSE
            RAISE EXCEPTION 'Invalid definition kind' USING ERRCODE = '23514';
    END CASE;
    IF p_kind = 'targets' AND content ? 'applicability' THEN
        required := required || ARRAY['applicability'];
        IF jsonb_typeof(content->'applicability') IS DISTINCT FROM 'object'
           OR NOT (content->'applicability') ?& ARRAY['universal','assertions']
           OR (content->'applicability') - ARRAY['universal','assertions'] <> '{}'::jsonb
           OR jsonb_typeof(content->'applicability'->'universal') IS DISTINCT FROM 'boolean'
           OR jsonb_typeof(content->'applicability'->'assertions') IS DISTINCT FROM 'object' THEN
            RAISE EXCEPTION 'Invalid applicability' USING ERRCODE = '23514';
        END IF;
        IF (SELECT count(*) FROM jsonb_each(content->'applicability'->'assertions')) > 500
           OR EXISTS (SELECT 1 FROM jsonb_each(content->'applicability'->'assertions') a
                      WHERE a.key !~ id_pattern OR jsonb_typeof(a.value) <> 'string'
                         OR a.value #>> '{}' NOT IN ('valid','missing','invalid','not_applicable')) THEN
            RAISE EXCEPTION 'Invalid applicability assertions' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF NOT content ?& required OR content - required <> '{}'::jsonb
        OR EXISTS (SELECT 1 FROM unnest(required) AS key
                   WHERE key LIKE '%_id' AND (content->>key ~ id_pattern) IS NOT TRUE) THEN
        RAISE EXCEPTION 'Invalid definition fields' USING ERRCODE = '23514';
    END IF;
    IF p_kind = 'instruments' THEN
        IF (content->>'measurement_type' IN
            ('knowledge', 'observed_performance', 'self_report', 'satisfaction', 'unclassified')) IS NOT TRUE
            OR (CASE WHEN content ? 'raw_unit'
                THEN (content->>'raw_unit' COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$') IS NOT TRUE
                ELSE NOT (jsonb_typeof(content->'scale_l') = 'number'
                    AND jsonb_typeof(content->'scale_u') = 'number'
                    AND (content->>'scale_l')::numeric >= -1000000000000
                    AND (content->>'scale_u')::numeric <= 1000000000000
                    AND (content->>'scale_l')::numeric < (content->>'scale_u')::numeric) END) THEN
            RAISE EXCEPTION 'Invalid instrument scale' USING ERRCODE = '23514';
        END IF;
    ELSIF p_kind = 'skill-maps' THEN
        IF (jsonb_typeof(content->'coverage_threshold') = 'number'
            AND (content->>'coverage_threshold')::numeric BETWEEN 0 AND 100) IS NOT TRUE THEN
            RAISE EXCEPTION 'Invalid coverage threshold' USING ERRCODE = '23514';
        END IF;
    ELSIF p_kind = 'targets' THEN
        IF (jsonb_typeof(content->'value') = 'number'
            AND (content->>'value')::numeric BETWEEN 0 AND 100
            AND content->>'valid_from' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND content->>'valid_until' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND (content->>'valid_from')::date < (content->>'valid_until')::date) IS NOT TRUE THEN
            RAISE EXCEPTION 'Invalid target window' USING ERRCODE = '23514';
        END IF;
    ELSIF content->>'selection_rule' IS DISTINCT FROM 'first_valid' THEN
        RAISE EXCEPTION 'Invalid attempt selection' USING ERRCODE = '23514';
    END IF;
    IF content ? 'items' THEN
        fields := CASE WHEN p_kind = 'instruments' THEN ARRAY['item_version_id', 'def_version']
            ELSE ARRAY['item_version_id', 'weight'] END;
        IF jsonb_typeof(content->'items') IS DISTINCT FROM 'array'
            OR jsonb_array_length(content->'items') NOT BETWEEN 1 AND 500 THEN
            RAISE EXCEPTION 'Invalid definition items' USING ERRCODE = '23514';
        END IF;
        FOR item IN SELECT value FROM jsonb_array_elements(content->'items') LOOP
            IF jsonb_typeof(item) IS DISTINCT FROM 'object'
                OR NOT item ?& fields OR item - fields <> '{}'::jsonb
                OR (item->>'item_version_id' ~ id_pattern) IS NOT TRUE
                OR (CASE WHEN p_kind = 'instruments'
                    THEN (item->>'def_version' COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,19}$') IS NOT TRUE
                    ELSE (jsonb_typeof(item->'weight') = 'string'
                        AND length(item->>'weight') <= 40
                        AND item->>'weight' ~ '^[0-9]+([.][0-9]+)?$'
                        AND (item->>'weight')::numeric > 0
                        AND (item->>'weight')::numeric <= 1000000000000) IS NOT TRUE END) THEN
                RAISE EXCEPTION 'Invalid definition item' USING ERRCODE = '23514';
            END IF;
        END LOOP;
        IF (SELECT count(DISTINCT value->>'item_version_id') FROM jsonb_array_elements(content->'items'))
                <> jsonb_array_length(content->'items') THEN
            RAISE EXCEPTION 'Duplicate definition items' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN content;
END;
$$;

-- A backend/transaction capability is writable only by this checked reader.
-- It prevents broad owner-role RLS policies or caller-spoofable GUC bypasses.
CREATE TABLE measure.aggregate_read_context (
 backend integer NOT NULL, transaction_id bigint NOT NULL,
 tenant_id uuid NOT NULL, program_id uuid NOT NULL, roster_id uuid NOT NULL,
 batch_id uuid NOT NULL, run_id uuid NOT NULL,
 PRIMARY KEY(backend,transaction_id,run_id)
);
REVOKE ALL ON measure.aggregate_read_context FROM PUBLIC, qisha_app;
ALTER TABLE measure.aggregate_read_context ENABLE ROW LEVEL SECURITY;
ALTER TABLE measure.aggregate_read_context FORCE ROW LEVEL SECURITY;
CREATE POLICY exact_transaction_owner ON measure.aggregate_read_context TO qisha_f05_03_owner
 USING(tenant_id=app.current_tenant() AND backend=pg_backend_pid() AND transaction_id=txid_current())
 WITH CHECK(tenant_id=app.current_tenant() AND backend=pg_backend_pid() AND transaction_id=txid_current());
CREATE FUNCTION measure.aggregate_read_allowed(t uuid,p uuid,r uuid,b uuid)
RETURNS boolean LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
 SELECT EXISTS(SELECT 1 FROM measure.aggregate_read_context c
  WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current()
    AND c.tenant_id=t AND (p IS NULL OR c.program_id=p)
    AND (r IS NULL OR c.roster_id=r) AND (b IS NULL OR c.batch_id=b))
$$;
REVOKE ALL ON FUNCTION measure.aggregate_read_allowed(uuid,uuid,uuid,uuid) FROM PUBLIC,qisha_app;
CREATE POLICY aggregate_reader ON core.roster_version FOR SELECT TO qisha_f05_03_owner
 USING(measure.aggregate_read_allowed(tenant_id,program_id,id,NULL));
CREATE POLICY aggregate_reader ON core.roster_membership FOR SELECT TO qisha_f05_03_owner
 USING(measure.aggregate_read_allowed(tenant_id,program_id,roster_id,NULL));
CREATE POLICY aggregate_reader ON "import".import_batch FOR SELECT TO qisha_f05_03_owner
 USING(measure.aggregate_read_allowed(tenant_id,program_id,NULL,id));
CREATE POLICY aggregate_reader ON "import".source_record FOR SELECT TO qisha_f05_03_owner
 USING(measure.aggregate_read_allowed(tenant_id,NULL,NULL,batch_id));
CREATE POLICY aggregate_reader ON measurement.observation FOR SELECT TO qisha_f05_03_owner
 USING(measure.aggregate_read_allowed(tenant_id,NULL,NULL,batch_id));
CREATE FUNCTION measure.authorize_aggregate_scopes(proof text,requests jsonb)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE actor record; item jsonb; assignment_id uuid; expected_duty text;
DECLARE held_assignments uuid[] := ARRAY[]::uuid[]; initial_role text; idx integer := 0;
BEGIN
 IF session_user <> 'qisha_app' OR jsonb_typeof(requests) IS DISTINCT FROM 'array' THEN
  RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
 END IF;
 IF jsonb_array_length(requests) NOT BETWEEN 1 AND 100 THEN
  RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
 END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND OR actor.active_role NOT IN ('OrgAdmin','TrainingManager','Trainer','MEOfficer','ExpertApprover') THEN
  RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
 END IF;
 initial_role := actor.active_role;
 expected_duty := CASE actor.active_role WHEN 'TrainingManager' THEN 'manager'
                    WHEN 'Trainer' THEN 'trainer' WHEN 'MEOfficer' THEN 'me' ELSE 'reviewer' END;
 -- Authorize ALL requested scopes before accessing runs or comparing definitions.
 FOR item IN SELECT value FROM jsonb_array_elements(requests) LOOP
  IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR NOT item ?& ARRAY[
       'tenant_id','program_id','cohort_id','group_id','roster_version_id']
     OR item - ARRAY['tenant_id','program_id','cohort_id','group_id','roster_version_id','run_id'] <> '{}'::jsonb
     OR (item->>'tenant_id')::uuid IS DISTINCT FROM actor.tenant_id
     OR (item->>'program_id') IS NULL OR (item->>'cohort_id') IS NULL
     OR (item->>'group_id') IS NULL OR (item->>'roster_version_id') IS NULL
     OR (item ? 'run_id' AND (item->>'run_id') IS NULL) THEN
   RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
  END IF;
  IF actor.active_role <> 'OrgAdmin' THEN
   IF NOT EXISTS(SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,
       (item->>'program_id')::uuid,(item->>'cohort_id')::uuid,(item->>'group_id')::uuid)) THEN
    RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
   END IF;
   SELECT s.id INTO assignment_id FROM core.staff_assignment s
    WHERE s.tenant_id=actor.tenant_id AND s.user_id=actor.user_id
     AND s.program_id=(item->>'program_id')::uuid AND s.cohort_id=(item->>'cohort_id')::uuid
     AND (s.group_id IS NULL OR s.group_id=(item->>'group_id')::uuid)
     AND s.duty=expected_duty AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
    ORDER BY s.id LIMIT 1 FOR SHARE;
   IF NOT FOUND THEN RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501'; END IF;
   held_assignments := array_append(held_assignments,assignment_id);
  END IF;
 END LOOP;
 -- Resample authority after every potentially blocking assignment lock.
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND OR actor.active_role IS DISTINCT FROM initial_role THEN
  RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
 END IF;
 IF actor.active_role <> 'OrgAdmin' THEN
  FOR item IN SELECT value FROM jsonb_array_elements(requests) LOOP
   idx := idx+1;
   IF NOT EXISTS(SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,
        (item->>'program_id')::uuid,(item->>'cohort_id')::uuid,(item->>'group_id')::uuid))
      OR NOT EXISTS(SELECT 1 FROM core.staff_assignment a WHERE a.id=held_assignments[idx]
         AND a.tenant_id=actor.tenant_id AND a.user_id=actor.user_id AND a.duty=expected_duty
         AND a.revoked_at IS NULL AND a.validity @> clock_timestamp()) THEN
    RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
   END IF;
  END LOOP;
 END IF;
END $$;
REVOKE ALL ON FUNCTION measure.authorize_aggregate_scopes(text,jsonb) FROM PUBLIC,qisha_app;
CREATE FUNCTION app.m06_read_aggregate_inputs(proof text, requests jsonb)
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
  RETURN QUERY SELECT r.id,r.snapshot_payload,r.result_payload,r.input_manifest_sha256,
      ARRAY(SELECT m.trainee_id FROM core.roster_membership m
            WHERE m.tenant_id=r.tenant_id AND m.program_id=r.program_id
              AND m.roster_id=r.roster_version_id AND m.eligible ORDER BY m.trainee_id),
      b.destination,b.id,b.destination_digest,
      coalesce((SELECT jsonb_agg(jsonb_build_object('id',sr.id::text,'row_locator',sr.row_locator,'cells',sr.cells))
         FROM "import".source_record sr JOIN measurement.observation o
          ON (o.tenant_id,o.batch_id,o.row_locator)=(sr.tenant_id,sr.batch_id,sr.row_locator)
         WHERE sr.tenant_id=b.tenant_id AND sr.batch_id=b.id AND o.status='accepted'
          AND b.validation->'result'->'fates'->>(sr.row_locator-1)='accepted'), '[]'::jsonb),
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
REVOKE ALL ON FUNCTION app.m06_read_aggregate_inputs(text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m06_read_aggregate_inputs(text,jsonb) TO qisha_app;

-- Immutable aggregate source-set receipts; exact metrics are reproduced from
-- these private immutable sources, never accepted from HTTP or SQL arguments.
CREATE TABLE measure.aggregate_run (
 tenant_id uuid NOT NULL REFERENCES core.tenant(id), id uuid NOT NULL,
 actor_id uuid NOT NULL, auth_epoch bigint NOT NULL, key_digest bytea NOT NULL,
 request_digest bytea NOT NULL, sources jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '5 minutes',
 PRIMARY KEY(tenant_id,id), UNIQUE(tenant_id,actor_id,auth_epoch,key_digest)
);
ALTER TABLE measure.aggregate_run ENABLE ROW LEVEL SECURITY;
ALTER TABLE measure.aggregate_run FORCE ROW LEVEL SECURITY;
CREATE POLICY aggregate_run_owner ON measure.aggregate_run TO qisha_f05_03_owner
 USING(tenant_id=app.current_tenant()) WITH CHECK(tenant_id=app.current_tenant());
CREATE TRIGGER aggregate_run_immutable BEFORE UPDATE OR DELETE ON measure.aggregate_run
 FOR EACH ROW EXECUTE FUNCTION measure.reject_history_change();
REVOKE ALL ON measure.aggregate_run FROM PUBLIC,qisha_app;
CREATE FUNCTION app.m06_resolve_aggregate_sources(proof text,csrf text,components jsonb)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE actor record; item jsonb; selected_id uuid; scopes jsonb := '[]'; resolved jsonb := '[]';
BEGIN
 IF session_user <> 'qisha_app' THEN RETURN NULL; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND OR actor.active_role <> 'MEOfficer' OR app.int001_csrf_valid(proof,csrf) IS DISTINCT FROM true THEN RETURN NULL; END IF;
 FOR item IN SELECT value FROM jsonb_array_elements(components) LOOP
  scopes := scopes || jsonb_build_array(item || jsonb_build_object('tenant_id',actor.tenant_id));
 END LOOP;
 -- Authorize only real requested scopes using current M01/M03 facts.
 -- No invented resource identity or caller-supplied authorization is used.
 PERFORM measure.authorize_aggregate_scopes(proof,scopes);
 FOR item IN SELECT value FROM jsonb_array_elements(scopes) LOOP
  SELECT r.id INTO selected_id FROM measure.calculation_run r
   WHERE r.tenant_id=actor.tenant_id AND r.program_id=(item->>'program_id')::uuid
    AND r.cohort_id=(item->>'cohort_id')::uuid AND r.group_id=(item->>'group_id')::uuid
    AND r.roster_version_id=(item->>'roster_version_id')::uuid
    AND NOT EXISTS(SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id))
   ORDER BY r.finished_at DESC,r.id DESC LIMIT 1 FOR SHARE;
  IF NOT FOUND THEN RETURN NULL; END IF;
  resolved := resolved || jsonb_build_array(item || jsonb_build_object('run_id',selected_id));
 END LOOP;
 RETURN resolved;
EXCEPTION WHEN insufficient_privilege OR invalid_text_representation OR invalid_parameter_value THEN
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF FOUND THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,resource_type,action,outcome,reason_code)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'measurement.aggregate_access',
         actor.user_id::text,actor.active_role,'R13','R','denied','aggregate_unavailable');
 END IF;
 RETURN jsonb_build_object('error','denied');
END $$;
REVOKE ALL ON FUNCTION app.m06_resolve_aggregate_sources(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m06_resolve_aggregate_sources(text,text,jsonb) TO qisha_app;
CREATE FUNCTION app.m06_commit_aggregate(proof text,csrf text,key text,request jsonb,requests jsonb)
RETURNS TABLE(id uuid,replayed boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE actor record; receipt measure.aggregate_run; source_set jsonb; confirmed integer;
DECLARE wanted bytea := sha256(convert_to(request::text,'UTF8')); key_hash bytea := sha256(convert_to(key,'UTF8'));
BEGIN
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF session_user <> 'qisha_app' OR NOT FOUND OR actor.active_role<>'MEOfficer'
    OR app.int001_csrf_valid(proof,csrf) IS DISTINCT FROM true THEN
  RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
 END IF;
 SELECT count(*) INTO confirmed FROM app.m06_read_aggregate_inputs(proof,requests) r WHERE r.run_id IS NOT NULL;
 IF confirmed<>jsonb_array_length(requests) THEN RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501'; END IF;
 IF jsonb_array_length(requests) NOT BETWEEN 2 AND 100
    OR (SELECT count(DISTINCT value->>'run_id') FROM jsonb_array_elements(requests))<>jsonb_array_length(requests) THEN
  RAISE EXCEPTION 'overlapping_participants' USING ERRCODE='23514';
 END IF;
 INSERT INTO measure.aggregate_read_context
 SELECT pg_backend_pid(),txid_current(),r.tenant_id,r.program_id,r.roster_version_id,r.batch_id,r.id
 FROM jsonb_array_elements(requests) q JOIN measure.calculation_run r
 ON r.tenant_id=actor.tenant_id AND r.id=(q.value->>'run_id')::uuid;
 IF (SELECT count(DISTINCT b.destination->'versions') FROM measure.aggregate_read_context c
     JOIN "import".import_batch b ON (b.tenant_id,b.id)=(c.tenant_id,c.batch_id)
     WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current())<>1
    OR (SELECT count(DISTINCT c.program_id) FROM measure.aggregate_read_context c
        WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current())<>1 THEN
  RAISE EXCEPTION 'INCOMPATIBLE_GROUPS' USING ERRCODE='23514';
 END IF;
 IF EXISTS(SELECT m.trainee_id FROM measure.aggregate_read_context c
     JOIN core.roster_membership m ON (m.tenant_id,m.roster_id)=(c.tenant_id,c.roster_id)
     WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current() AND m.eligible
     GROUP BY m.trainee_id HAVING count(*)>1) THEN
  RAISE EXCEPTION 'overlapping_participants' USING ERRCODE='23514';
 END IF;
 DELETE FROM measure.aggregate_read_context c WHERE c.backend=pg_backend_pid() AND c.transaction_id=txid_current();
 SELECT jsonb_agg(jsonb_build_object('id',r.id,'manifest_sha256',r.input_manifest_sha256) ORDER BY r.id)
 INTO source_set FROM jsonb_array_elements(requests) q JOIN measure.calculation_run r
  ON r.tenant_id=actor.tenant_id AND r.id=(q.value->>'run_id')::uuid;
 PERFORM pg_advisory_xact_lock(hashtextextended(actor.tenant_id::text||actor.user_id::text||encode(key_hash,'hex'),0));
 PERFORM measure.authorize_aggregate_scopes(proof,requests);
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND OR actor.active_role<>'MEOfficer' OR app.int001_csrf_valid(proof,csrf) IS DISTINCT FROM true THEN
  RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
 END IF;
 SELECT * INTO receipt FROM measure.aggregate_run a WHERE a.tenant_id=actor.tenant_id
   AND a.actor_id=actor.user_id AND a.auth_epoch=actor.auth_epoch AND a.key_digest=key_hash;
 IF FOUND THEN
  IF receipt.request_digest<>wanted OR receipt.sources<>source_set OR receipt.expires_at<=clock_timestamp() THEN
   RAISE EXCEPTION 'idempotency conflict' USING ERRCODE='23505';
  END IF;
  RETURN QUERY SELECT receipt.id,true; RETURN;
 END IF;
 INSERT INTO measure.aggregate_run(tenant_id,id,actor_id,auth_epoch,key_digest,request_digest,sources)
 VALUES(actor.tenant_id,gen_random_uuid(),actor.user_id,actor.auth_epoch,key_hash,wanted,source_set) RETURNING * INTO receipt;
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,resource_type,resource_id,action,outcome)
 VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'calc.aggregate_requested',actor.user_id::text,
        actor.active_role,'R13',receipt.id::text,'R','succeeded');
 RETURN QUERY SELECT receipt.id,false;
END $$;
REVOKE ALL ON FUNCTION app.m06_commit_aggregate(text,text,text,jsonb,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m06_commit_aggregate(text,text,text,jsonb,jsonb) TO qisha_app;

RESET ROLE;
