-- Controlled disposable profile: decision_loop reports (API-RP-01/02/03) on the M11 release of their run.
-- Requires 046 and 057. The rows are those of a cohort summary. The traces are opaque references.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- The run of a recommendation whose own metric M11 has released, or NULL.
CREATE FUNCTION decision.reported_run(t uuid, p_id uuid) RETURNS uuid
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT r.run_id FROM decision.recommendation r
    JOIN decision.recommendation_rule_version rule ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
    WHERE (r.tenant_id, r.id) = (t, replace(p_id::text, '-', '')) AND r.state IN ('draft', 'pending_review')
      AND m11_private.metric_released(t, r.run_id, rule.content->>'metric')
$$;

-- The current traces of one run that the caller may see (W04-03 13.3.2), by draft identifier.
-- A draft and its state need R16 READ. A decided draft must also show its decision, and the
-- access matrix gives no role R17 READ, so its entry is omitted without a marker.
CREATE FUNCTION decision.report_traces(proof text, p_run uuid, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record; run measure.calculation_run;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT * INTO run FROM measure.calculation_run r WHERE (r.tenant_id, r.id) = (actor.tenant_id, p_run);
    IF run.id IS NULL OR actor.active_role NOT IN ('TrainingManager', 'MEOfficer') OR decision.staff_level(
            proof, run.program_id, run.cohort_id, run.group_id,
            CASE actor.active_role WHEN 'MEOfficer' THEN 'me' ELSE 'manager' END) IS NULL THEN
        RETURN '[]';
    END IF;
    RETURN coalesce((
        SELECT jsonb_agg(jsonb_build_object('draft_ref', r.id::uuid, 'review_state', coalesce(latest.status, r.state))
                         ORDER BY r.id::uuid::text)
        FROM decision.recommendation r
        LEFT JOIN LATERAL (
            SELECT c.cycle FROM decision.review_cycle c WHERE (c.tenant_id, c.recommendation_id) = (r.tenant_id, r.id)
            ORDER BY c.cycle DESC LIMIT 1) head ON true
        LEFT JOIN LATERAL (
            SELECT c.status FROM decision.review_coordination_command c
            WHERE (c.tenant_id, c.recommendation_id, c.cycle) = (r.tenant_id, r.id, head.cycle)
            ORDER BY c.revision DESC LIMIT 1) latest ON true
        WHERE (r.tenant_id, r.run_id) = (run.tenant_id, run.id)
          AND (p_id IS NULL OR r.id = replace(p_id::text, '-', ''))
          AND decision.reported_run(r.tenant_id, r.id::uuid) = run.id
          AND NOT EXISTS (SELECT 1 FROM decision.review h
                          WHERE (h.tenant_id, h.recommendation_id, h.review_cycle) = (r.tenant_id, r.id, head.cycle))
    ), '[]');
END $$;
REVOKE ALL ON FUNCTION decision.reported_run(uuid, uuid), decision.report_traces(text, uuid, uuid)
    FROM PUBLIC, qisha_app;

ALTER TABLE gov.report_snapshot ADD COLUMN traces jsonb NOT NULL DEFAULT '[]';
DO $$
DECLARE old text;
BEGIN
    FOR old IN SELECT conname FROM pg_constraint WHERE conrelid = 'gov.report_snapshot'::regclass AND (
            contype = 'c' AND pg_get_constraintdef(oid) LIKE '%cohort_summary%'
            OR contype = 'u' AND pg_get_constraintdef(oid) LIKE '%projection_sha256%') LOOP
        EXECUTE format('ALTER TABLE gov.report_snapshot DROP CONSTRAINT %I', old);
    END LOOP;
END $$;
ALTER TABLE gov.report_snapshot ADD CONSTRAINT report_snapshot_type CHECK (
    report_type = 'decision_loop' OR report_type = 'cohort_summary' AND traces = '[]');
-- The same release of the same run, in the same context and with the same traces, is the same report.
CREATE UNIQUE INDEX report_snapshot_identity ON gov.report_snapshot (
    tenant_id, report_type, run_id, release_id, context, projection_sha256, md5(traces::text));

CREATE OR REPLACE FUNCTION app.m11_open_report(proof text, csrf text, key text, request jsonb) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; receipt m11_private.report_request; runs uuid[]; reason text;
BEGIN
 reason := app.m11_authorize_report(proof,csrf,coalesce(request->'scope','{}'::jsonb));
 IF reason IS NOT NULL THEN RETURN jsonb_build_object('refusal',reason); END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 -- Tenant releases, and requests under one key, are serialized from here on.
 PERFORM 1 FROM m11_private.release_history h WHERE h.tenant_id=actor.tenant_id FOR UPDATE;
 SELECT * INTO receipt FROM m11_private.report_request q
  WHERE q.tenant_id=actor.tenant_id AND q.actor_id=actor.user_id AND q.auth_epoch=actor.auth_epoch
    AND q.key_digest=sha256(convert_to(key,'UTF8'));
 IF FOUND THEN
  IF receipt.request_digest=sha256(convert_to(request::text,'UTF8'))
     AND receipt.expires_at > clock_timestamp() THEN
   RETURN jsonb_build_object('replay',true,'report_id',receipt.report_id);
  END IF;
  PERFORM m11_private.refuse_report(actor.tenant_id,actor.user_id,actor.active_role,'C','idempotency_key_reused');
  RETURN jsonb_build_object('refusal','idempotency_key_reused');
 END IF;
 runs := ARRAY(SELECT r.id FROM measure.calculation_run r WHERE r.tenant_id=actor.tenant_id
   AND r.program_id=(request->'scope'->>'program_id')::uuid
   AND r.cohort_id=(request->'scope'->>'cohort_id')::uuid
   AND r.group_id=(request->'scope'->>'group_id')::uuid
   AND NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id))
   LIMIT 2);
 -- A named recommendation settles the run. An unknown, foreign or unreleased one names none.
 IF request ? 'recommendation_id' THEN
  runs := ARRAY(SELECT r.id FROM measure.calculation_run r
    WHERE r.id = decision.reported_run(actor.tenant_id,(request->>'recommendation_id')::uuid)
      AND r.tenant_id=actor.tenant_id AND r.program_id=(request->'scope'->>'program_id')::uuid
      AND r.cohort_id=(request->'scope'->>'cohort_id')::uuid AND r.group_id=(request->'scope'->>'group_id')::uuid
      AND NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id)));
 END IF;
 -- The contract names no run, and nothing approved ranks two current runs.
 IF cardinality(runs) <> 1 THEN RETURN jsonb_build_object('run',NULL); END IF;
 RETURN jsonb_build_object('run',m11_private.report_run(actor.tenant_id,runs[1]));
END $$;

CREATE OR REPLACE FUNCTION app.m11_store_report(proof text, csrf text, key text, request jsonb,
  p_run uuid, p_release uuid, p_context jsonb, p_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; run record; report gov.report_snapshot; shown jsonb := '[]';
BEGIN
 IF app.m11_authorize_report(proof,csrf,coalesce(request->'scope','{}'::jsonb)) IS NOT NULL THEN
  RAISE EXCEPTION 'report unavailable' USING ERRCODE='42501';
 END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF p_release IS NOT NULL THEN
  SELECT r.* INTO run FROM measure.calculation_run r
   WHERE r.tenant_id=actor.tenant_id AND r.id=p_run
     AND r.program_id=(request->'scope'->>'program_id')::uuid
     AND r.cohort_id=(request->'scope'->>'cohort_id')::uuid
     AND r.group_id=(request->'scope'->>'group_id')::uuid FOR SHARE;
  IF NOT FOUND
     OR EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(run.tenant_id,run.id))
     OR NOT EXISTS (SELECT 1 FROM m11_private.release_run b
       JOIN m11_private.release_history h ON h.tenant_id=b.tenant_id AND h.state='complete'
       JOIN gov.released_cell_ledger l ON (l.tenant_id,l.release_id)=(b.tenant_id,b.release_id) AND l.state='released'
      WHERE b.tenant_id=run.tenant_id AND b.run_id=run.id AND b.release_id=p_release)
     OR NOT p_context ?& ARRAY['run_ref','version_set','period','source_refs','result_status']
     OR p_context - ARRAY['run_ref','version_set','period','source_refs','result_status'] <> '{}'::jsonb
     OR jsonb_path_exists(p_context,'$.** ? (@.type() == "number")')
     OR p_context->>'run_ref' IS DISTINCT FROM run.id::text
     OR p_context->'version_set'->>'roster_version_id' IS DISTINCT FROM run.roster_version_id::text
     OR p_context->'source_refs' IS DISTINCT FROM
        jsonb_build_array(jsonb_build_object('kind','approved_import_batch','ref',run.batch_id)) THEN
   RAISE EXCEPTION 'report unavailable' USING ERRCODE='42501';
  END IF;
  IF request->>'report_type' = 'decision_loop' THEN
   shown := decision.report_traces(proof,run.id,(request->>'recommendation_id')::uuid);
  END IF;
  INSERT INTO gov.report_snapshot(tenant_id,report_type,run_id,release_id,context,projection_sha256,created_by,traces)
  VALUES(actor.tenant_id,request->>'report_type',run.id,p_release,p_context,p_digest,actor.user_id,shown)
  ON CONFLICT DO NOTHING;
  SELECT * INTO STRICT report FROM gov.report_snapshot s
   WHERE s.tenant_id=actor.tenant_id AND s.report_type=request->>'report_type' AND s.run_id=run.id
     AND s.release_id=p_release AND s.context=p_context AND s.projection_sha256=p_digest AND s.traces=shown;
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,resource_id,action,outcome,policy_version,reference)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'report.generated',actor.user_id::text,
      actor.active_role,'R22',report.id::text,'C','succeeded','qisha-access-matrix-1.0.0',p_release::text);
 ELSE
  PERFORM m11_private.refuse_report(actor.tenant_id,actor.user_id,actor.active_role,'C','report_withheld');
 END IF;
 INSERT INTO m11_private.report_request(tenant_id,actor_id,auth_epoch,key_digest,request_digest,report_id)
 VALUES(actor.tenant_id,actor.user_id,actor.auth_epoch,sha256(convert_to(key,'UTF8')),
     sha256(convert_to(request::text,'UTF8')),report.id);
 RETURN jsonb_build_object('id',report.id,'traces',shown,'generated_at',
   to_char(report.generated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"'));
END $$;

CREATE OR REPLACE FUNCTION app.m11_resolve_report(proof text, p_report uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; shown jsonb := '[]'; report gov.report_snapshot; run jsonb;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'report unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN jsonb_build_object('session',false); END IF;
 BEGIN
  SELECT * INTO report FROM gov.report_snapshot s WHERE s.tenant_id=actor.tenant_id AND s.id=p_report;
  IF NOT FOUND THEN RAISE EXCEPTION 'report unavailable' USING ERRCODE='42501'; END IF;
  run := m11_private.report_run(actor.tenant_id,report.run_id);
  PERFORM m11_private.authorize_report_scope(proof,actor.tenant_id,run->'request');
 EXCEPTION WHEN insufficient_privilege THEN
  PERFORM m11_private.refuse_report(actor.tenant_id,actor.user_id,actor.active_role,'R','report_unavailable');
  RETURN NULL;
 END;
 -- Show a stored trace only while the loop still proves the same one to this caller.
 IF report.traces <> '[]' THEN
  SELECT coalesce(jsonb_agg(kept.value ORDER BY kept.value->>'draft_ref'),'[]') INTO shown
    FROM jsonb_array_elements(report.traces) kept
   WHERE kept.value IN (SELECT value FROM jsonb_array_elements(decision.report_traces(proof,report.run_id,NULL)));
 END IF;
 RETURN run || jsonb_build_object('id',report.id,'traces',shown,'report_type',report.report_type,
   'release_id',report.release_id,'context',report.context,'digest',report.projection_sha256,
   'generated_at',to_char(report.generated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"'));
END $$;
RESET ROLE;
