-- Controlled disposable profile: re-read staleness after the run lock is held.
-- Successor of app.m06_read_aggregate_inputs from 030; grants are retained.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
SET ROLE qisha_f05_03_owner;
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

-- Serialize every stale marker with readers, whether or not the writer locks first.
CREATE FUNCTION measure.lock_run_before_status() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
 PERFORM 1 FROM measure.calculation_run r
  WHERE r.tenant_id=NEW.tenant_id AND r.id=NEW.run_id FOR UPDATE;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION measure.lock_run_before_status() FROM PUBLIC;
CREATE TRIGGER result_status_event_lock_run BEFORE INSERT ON measure.result_status_event
 FOR EACH ROW EXECUTE FUNCTION measure.lock_run_before_status();
RESET ROLE;
