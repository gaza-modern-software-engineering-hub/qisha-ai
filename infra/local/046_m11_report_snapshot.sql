-- Controlled disposable profile: report snapshots bound to the M11 release ledger (API-RP-01/02/03).
-- Depends on canonical 030 and 042. A snapshot holds references only: no count, no value and no
-- suppression decision of its own. 042 stays the single ledger.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
SET ROLE qisha_f05_03_owner;

CREATE TABLE gov.report_snapshot (
 tenant_id uuid NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(),
 -- A decision loop report needs persisted, separately authorized loop evidence.
 report_type text NOT NULL CHECK (report_type = 'cohort_summary'),
 run_id uuid NOT NULL, release_id uuid NOT NULL,
 context jsonb NOT NULL,
 projection_sha256 text NOT NULL CHECK (projection_sha256 ~ '^[a-f0-9]{64}$'),
 created_by uuid NOT NULL,
 generated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (tenant_id, id),
 -- The same release of the same run in the same context is the same report.
 UNIQUE (tenant_id, report_type, run_id, release_id, context, projection_sha256),
 FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run (tenant_id, id),
 FOREIGN KEY (tenant_id, run_id, release_id)
  REFERENCES m11_private.release_run (tenant_id, run_id, release_id)
);
-- Idempotency receipts. A withheld outcome has a receipt and no snapshot.
CREATE TABLE m11_private.report_request (
 tenant_id uuid NOT NULL REFERENCES core.tenant(id),
 actor_id uuid NOT NULL, auth_epoch bigint NOT NULL,
 key_digest bytea NOT NULL, request_digest bytea NOT NULL,
 report_id uuid,
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp() + interval '5 minutes',
 PRIMARY KEY (tenant_id, actor_id, auth_epoch, key_digest),
 FOREIGN KEY (tenant_id, report_id) REFERENCES gov.report_snapshot (tenant_id, id)
);
CREATE TRIGGER protect_report_snapshot BEFORE UPDATE OR DELETE ON gov.report_snapshot
 FOR EACH ROW EXECUTE FUNCTION m11_private.reject_history_change();
CREATE TRIGGER protect_report_request BEFORE UPDATE OR DELETE ON m11_private.report_request
 FOR EACH ROW EXECUTE FUNCTION m11_private.reject_history_change();
ALTER TABLE gov.report_snapshot ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.report_snapshot FORCE ROW LEVEL SECURITY;
ALTER TABLE m11_private.report_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE m11_private.report_request FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_owner ON gov.report_snapshot TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant_owner ON m11_private.report_request TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
REVOKE ALL ON gov.report_snapshot, m11_private.report_request FROM PUBLIC, qisha_app;

CREATE FUNCTION m11_private.refuse_report(t uuid, p_actor uuid, p_role text, p_action text, p_reason text)
RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
     resource_type,action,outcome,reason_code,policy_version)
 VALUES(t,gen_random_uuid()::text,clock_timestamp(),'access.decision',p_actor::text,p_role,
     'R22',p_action,'denied',p_reason,'qisha-access-matrix-1.0.0')
$$;
REVOKE ALL ON FUNCTION m11_private.refuse_report(uuid,uuid,text,text,text) FROM PUBLIC, qisha_app;

-- Authority over the group itself, before any run is looked up. The authorizer
-- requires a roster field but does not use it, so the nil identifier stands in.
CREATE FUNCTION m11_private.authorize_report_scope(proof text, t uuid, scope jsonb) RETURNS void
LANGUAGE sql SET search_path = pg_catalog AS $$
 SELECT measure.authorize_aggregate_scopes(proof, jsonb_build_array(jsonb_build_object(
   'tenant_id',t,'program_id',scope->>'program_id','cohort_id',scope->>'cohort_id',
   'group_id',scope->>'group_id','roster_version_id','00000000-0000-0000-0000-000000000000')))
$$;
REVOKE ALL ON FUNCTION m11_private.authorize_report_scope(text,uuid,jsonb) FROM PUBLIC, qisha_app;

CREATE FUNCTION m11_private.report_run(t uuid, p_run uuid) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
 SELECT jsonb_build_object('request',jsonb_build_object('tenant_id',r.tenant_id,'program_id',r.program_id,
    'cohort_id',r.cohort_id,'group_id',r.group_id,'roster_version_id',r.roster_version_id,'run_id',r.id),
    'period_start',lower(c.period)::text,'period_end',upper(c.period)::text)
   FROM measure.calculation_run r JOIN core.cohort c ON c.tenant_id=r.tenant_id AND c.id=r.cohort_id
  WHERE r.tenant_id=t AND r.id=p_run
$$;
REVOKE ALL ON FUNCTION m11_private.report_run(uuid,uuid) FROM PUBLIC, qisha_app;

-- Session, CSRF and role, then the exact group when one is given. A refusal is
-- audited here and returned, so that the caller can commit it before denying.
CREATE FUNCTION app.m11_authorize_report(proof text, csrf text, scope jsonb) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; reason text;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'report unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN 'unauthenticated'; END IF;
 IF app.int001_csrf_valid(proof,csrf) IS DISTINCT FROM true THEN reason := 'csrf_rejected';
 ELSIF actor.active_role NOT IN ('TrainingManager','MEOfficer') THEN reason := 'forbidden';
 ELSIF scope IS NOT NULL THEN
  BEGIN
   PERFORM m11_private.authorize_report_scope(proof,actor.tenant_id,scope);
  EXCEPTION WHEN insufficient_privilege THEN reason := 'not_found';
  END;
 END IF;
 IF reason IS NOT NULL THEN
  PERFORM m11_private.refuse_report(actor.tenant_id,actor.user_id,actor.active_role,'C',reason);
 END IF;
 RETURN reason;
END $$;
REVOKE ALL ON FUNCTION app.m11_authorize_report(text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_authorize_report(text,text,jsonb) TO qisha_app;

-- request: {"report_type": text, "scope": {program_id, cohort_id, group_id}}.
CREATE FUNCTION app.m11_open_report(proof text, csrf text, key text, request jsonb) RETURNS jsonb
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
 -- The contract names no run, and nothing approved ranks two current runs.
 IF cardinality(runs) <> 1 THEN RETURN jsonb_build_object('run',NULL); END IF;
 RETURN jsonb_build_object('run',m11_private.report_run(actor.tenant_id,runs[1]));
END $$;
REVOKE ALL ON FUNCTION app.m11_open_report(text,text,text,jsonb) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_open_report(text,text,text,jsonb) TO qisha_app;

-- The only writer of snapshots. Without a release it records a withheld outcome.
CREATE FUNCTION app.m11_store_report(proof text, csrf text, key text, request jsonb,
  p_run uuid, p_release uuid, p_context jsonb, p_digest text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; run record; report gov.report_snapshot;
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
  INSERT INTO gov.report_snapshot(tenant_id,report_type,run_id,release_id,context,projection_sha256,created_by)
  VALUES(actor.tenant_id,request->>'report_type',run.id,p_release,p_context,p_digest,actor.user_id)
  ON CONFLICT DO NOTHING;
  SELECT * INTO STRICT report FROM gov.report_snapshot s
   WHERE s.tenant_id=actor.tenant_id AND s.report_type=request->>'report_type' AND s.run_id=run.id
     AND s.release_id=p_release AND s.context=p_context AND s.projection_sha256=p_digest;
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
 RETURN jsonb_build_object('id',report.id,'generated_at',
   to_char(report.generated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"'));
END $$;
REVOKE ALL ON FUNCTION app.m11_store_report(text,text,text,jsonb,uuid,uuid,jsonb,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_store_report(text,text,text,jsonb,uuid,uuid,jsonb,text) TO qisha_app;

-- Unknown, foreign and out-of-scope reports look alike and are audited alike.
CREATE FUNCTION app.m11_resolve_report(proof text, p_report uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; report gov.report_snapshot; run jsonb;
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
 RETURN run || jsonb_build_object('id',report.id,'report_type',report.report_type,
   'release_id',report.release_id,'context',report.context,'digest',report.projection_sha256,
   'generated_at',to_char(report.generated_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"'));
END $$;
REVOKE ALL ON FUNCTION app.m11_resolve_report(text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_resolve_report(text,uuid) TO qisha_app;

-- Whether replaying a release would return that release: same rule and order as the replay
-- branch of 042. It only narrows a list; the replay itself still decides.
CREATE FUNCTION m11_private.release_replays(t uuid, p_release uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
 SELECT EXISTS (SELECT 1 FROM m11_private.release_history h WHERE h.tenant_id=t AND h.state='complete')
  AND p_release = (
   SELECT l.release_id FROM gov.released_cell_ledger l
     JOIN gov.released_cell_ledger own ON own.tenant_id=l.tenant_id AND own.release_id=p_release
      AND own.cell_name='E' AND own.cell_key=l.cell_key AND own.fingerprint=l.fingerprint
    WHERE l.tenant_id=t GROUP BY l.release_id, l.history_epoch
   HAVING min(l.k_applied) >= (
     SELECT greatest(5,max(c.k_applied)) FROM gov.released_cell_ledger c
       JOIN m11_private.release_member m USING (tenant_id,release_id,cell_name)
      WHERE c.tenant_id=t AND m.member_token IN (SELECT p.member_token FROM m11_private.release_member p
        WHERE p.tenant_id=t AND p.release_id=p_release))
    ORDER BY l.history_epoch DESC LIMIT 1)
$$;
REVOKE ALL ON FUNCTION m11_private.release_replays(uuid,uuid) FROM PUBLIC, qisha_app;

-- Candidate identifiers inside the caller's own scopes, without those that are known to be
-- withheld. Each is still decided on its own.
CREATE FUNCTION app.m11_list_reports(proof text, after_report uuid, page_size integer) RETURNS uuid[]
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; scope record; allowed jsonb := '[]'; refused boolean := false;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'report unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN NULL; END IF;
 FOR scope IN SELECT DISTINCT r.program_id,r.cohort_id,r.group_id FROM gov.report_snapshot s
     JOIN measure.calculation_run r ON (r.tenant_id,r.id)=(s.tenant_id,s.run_id)
     WHERE s.tenant_id=actor.tenant_id LOOP
  BEGIN
   PERFORM m11_private.authorize_report_scope(proof,actor.tenant_id,to_jsonb(scope));
   allowed := allowed || jsonb_build_array(to_jsonb(scope));
  EXCEPTION WHEN insufficient_privilege THEN refused := true;
  END;
 END LOOP;
 IF refused AND allowed = '[]' THEN
  PERFORM m11_private.refuse_report(actor.tenant_id,actor.user_id,actor.active_role,'R','report_unavailable');
 END IF;
 RETURN ARRAY(SELECT s.id FROM gov.report_snapshot s
   JOIN measure.calculation_run r ON (r.tenant_id,r.id)=(s.tenant_id,s.run_id)
   JOIN jsonb_to_recordset(allowed) a(program_id uuid,cohort_id uuid,group_id uuid)
     ON (a.program_id,a.cohort_id,a.group_id)=(r.program_id,r.cohort_id,r.group_id)
  WHERE s.tenant_id=actor.tenant_id
    AND (after_report IS NULL OR s.id > after_report)
    AND NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id))
    AND s.context->'period' = (SELECT jsonb_build_object('starts_at',lower(c.period)::text||'T00:00:00Z',
         'ends_at',upper(c.period)::text||'T00:00:00Z') FROM core.cohort c WHERE (c.tenant_id,c.id)=(r.tenant_id,r.cohort_id))
    AND m11_private.release_replays(s.tenant_id,s.release_id)
  ORDER BY s.id LIMIT page_size);
END $$;
REVOKE ALL ON FUNCTION app.m11_list_reports(text,uuid,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_list_reports(text,uuid,integer) TO qisha_app;
RESET ROLE;
