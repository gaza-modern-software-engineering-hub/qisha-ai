-- Controlled disposable profile: narrowly authorized R13 aggregate inputs.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
SET ROLE qisha_f05_03_owner;
-- A backend/transaction capability is writable only by this checked reader.
-- It prevents broad owner-role RLS policies or caller-spoofable GUC bypasses.
CREATE TABLE measure.aggregate_read_context (
 backend integer NOT NULL, transaction_id bigint NOT NULL,
 tenant_id uuid NOT NULL, program_id uuid NOT NULL, roster_id uuid NOT NULL,
 batch_id uuid NOT NULL, run_id uuid NOT NULL,
 PRIMARY KEY(backend,transaction_id,run_id)
);
REVOKE ALL ON measure.aggregate_read_context FROM PUBLIC, qisha_app;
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
CREATE FUNCTION app.m06_read_aggregate_inputs(proof text, requests jsonb)
RETURNS TABLE (run_id uuid, snapshot_payload text, result_payload text,
              manifest_sha256 text, eligible_ids uuid[], destination jsonb,
              batch_id uuid, destination_sha256 text, source_rows jsonb)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; item jsonb; assignment_id uuid; expected_duty text;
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
 expected_duty := CASE actor.active_role WHEN 'TrainingManager' THEN 'manager'
                    WHEN 'Trainer' THEN 'trainer' WHEN 'MEOfficer' THEN 'me' ELSE 'reviewer' END;
 -- Authorize ALL requested scopes before accessing runs or comparing definitions.
 FOR item IN SELECT value FROM jsonb_array_elements(requests) LOOP
  IF jsonb_typeof(item) IS DISTINCT FROM 'object' OR NOT item ?& ARRAY[
       'tenant_id','program_id','cohort_id','group_id','roster_version_id','run_id']
     OR item - ARRAY['tenant_id','program_id','cohort_id','group_id','roster_version_id','run_id'] <> '{}'::jsonb
     OR (item->>'tenant_id')::uuid IS DISTINCT FROM actor.tenant_id
     OR (item->>'program_id') IS NULL OR (item->>'cohort_id') IS NULL
     OR (item->>'group_id') IS NULL OR (item->>'roster_version_id') IS NULL
     OR (item->>'run_id') IS NULL THEN
   RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
  END IF;
  IF actor.active_role <> 'OrgAdmin' THEN
   IF (item->>'program_id')::uuid IS DISTINCT FROM actor.program_id
      OR (actor.cohort_id IS NOT NULL AND (item->>'cohort_id')::uuid IS DISTINCT FROM actor.cohort_id)
      OR (actor.group_id IS NOT NULL AND (item->>'group_id')::uuid IS DISTINCT FROM actor.group_id) THEN
    RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501';
   END IF;
   SELECT s.id INTO assignment_id FROM core.staff_assignment s
    WHERE s.tenant_id=actor.tenant_id AND s.user_id=actor.user_id
     AND s.program_id=(item->>'program_id')::uuid AND s.cohort_id=(item->>'cohort_id')::uuid
     AND (s.group_id IS NULL OR s.group_id=(item->>'group_id')::uuid)
     AND s.duty=expected_duty AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
    ORDER BY s.id LIMIT 1 FOR SHARE;
   IF NOT FOUND THEN RAISE EXCEPTION 'aggregate unavailable' USING ERRCODE='42501'; END IF;
  END IF;
 END LOOP;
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
          AND b.validation->'result'->'fates'->>(sr.row_locator-1)='accepted'), '[]'::jsonb)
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
    AND NOT EXISTS(SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id));
 END LOOP;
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
                     NULL::jsonb,NULL::uuid,NULL::text,NULL::jsonb;
END $$;
REVOKE ALL ON FUNCTION app.m06_read_aggregate_inputs(text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m06_read_aggregate_inputs(text,jsonb) TO qisha_app;
RESET ROLE;
