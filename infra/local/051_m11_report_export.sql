-- Controlled disposable profile: exports of stored aggregate reports (API-RP-04/05, FR-028).
-- Depends on canonical 010, 030, 042 and 046. The file is streamed and never stored: an export
-- keeps references only, and the digest of its bytes stays in the audit event.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
SET ROLE qisha_f05_03_owner;

CREATE TABLE gov.export_request (
 tenant_id uuid NOT NULL, id uuid NOT NULL DEFAULT gen_random_uuid(),
 report_id uuid NOT NULL, grant_id uuid NOT NULL, actor_id uuid NOT NULL,
 actor_role text NOT NULL CHECK (actor_role = 'MEOfficer'),
 requested_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY (tenant_id, id),
 FOREIGN KEY (tenant_id, report_id) REFERENCES gov.report_snapshot (tenant_id, id),
 FOREIGN KEY (tenant_id, grant_id) REFERENCES gov.scoped_grant (tenant_id, id),
 FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id)
);
-- W04-02: the grant is an export grant of the same person, in force at the time of the export.
CREATE FUNCTION m11_private.check_export_grant() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 IF NOT EXISTS (SELECT 1 FROM gov.scoped_grant g WHERE (g.tenant_id,g.id)=(NEW.tenant_id,NEW.grant_id)
     AND (g.grant_type,g.resource,g.purpose_code)=('aggregate_export','R23','AGGREGATE_EXPORT')
     AND (g.subject_user_id,g.grantee_role)=(NEW.actor_id,NEW.actor_role)
     AND g.revoked_at IS NULL AND g.validity @> NEW.requested_at) THEN
  RAISE EXCEPTION 'An active export grant is required' USING ERRCODE='23514';
 END IF;
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION m11_private.check_export_grant() FROM PUBLIC, qisha_app;
CREATE TRIGGER require_export_grant BEFORE INSERT ON gov.export_request
 FOR EACH ROW EXECUTE FUNCTION m11_private.check_export_grant();
CREATE TRIGGER protect_export_request BEFORE UPDATE OR DELETE ON gov.export_request
 FOR EACH ROW EXECUTE FUNCTION m11_private.reject_history_change();
ALTER TABLE gov.export_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.export_request FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_owner ON gov.export_request TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
REVOKE ALL ON gov.export_request FROM PUBLIC, qisha_app;

CREATE FUNCTION m11_private.refuse_export(t uuid, p_actor uuid, p_role text, p_action text, p_reason text)
RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
     resource_type,action,outcome,reason_code,policy_version)
 VALUES(t,gen_random_uuid()::text,clock_timestamp(),'access.decision',p_actor::text,p_role,
     'R23',p_action,'denied',p_reason,'qisha-access-matrix-1.0.0')
$$;
REVOKE ALL ON FUNCTION m11_private.refuse_export(uuid,uuid,text,text,text) FROM PUBLIC, qisha_app;

-- Whether a stored report is still shown: the conditions of app.m11_list_reports (046) on one row.
CREATE FUNCTION m11_private.report_is_shown(t uuid, p_report uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
 SELECT EXISTS (SELECT 1 FROM gov.report_snapshot s
   JOIN measure.calculation_run r ON (r.tenant_id,r.id)=(s.tenant_id,s.run_id)
   JOIN core.cohort c ON (c.tenant_id,c.id)=(r.tenant_id,r.cohort_id)
  WHERE (s.tenant_id,s.id)=(t,p_report)
    AND NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id))
    AND s.context->'period' = jsonb_build_object('starts_at',lower(c.period)::text||'T00:00:00Z',
         'ends_at',upper(c.period)::text||'T00:00:00Z')
    AND m11_private.release_replays(s.tenant_id,s.release_id))
$$;
REVOKE ALL ON FUNCTION m11_private.report_is_shown(uuid,uuid) FROM PUBLIC, qisha_app;

-- Session, CSRF, role, the exact group of the report, step-up and, for the export itself, the
-- grant. The session lock holds the tenant fence, so no revocation can commit in between.
-- A refusal is audited here and returned, so that the caller can commit it before denying.
CREATE FUNCTION app.m11_authorize_export(proof text, csrf text, p_report uuid, p_grant uuid,
  check_grant boolean) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; scope record; reason text;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'export unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN 'unauthenticated'; END IF;
 IF app.int001_csrf_valid(proof,csrf) IS DISTINCT FROM true THEN reason := 'csrf_rejected';
 ELSIF actor.active_role <> 'MEOfficer' THEN reason := 'forbidden';
 ELSE
  SELECT r.program_id,r.cohort_id,r.group_id INTO scope FROM gov.report_snapshot s
    JOIN measure.calculation_run r ON (r.tenant_id,r.id)=(s.tenant_id,s.run_id)
   WHERE s.tenant_id=actor.tenant_id AND s.id=p_report;
  IF NOT FOUND THEN reason := 'not_found';
  ELSE
   BEGIN
    PERFORM m11_private.authorize_report_scope(proof,actor.tenant_id,to_jsonb(scope));
   EXCEPTION WHEN insufficient_privilege THEN reason := 'not_found';
   END;
  END IF;
  IF reason IS NULL THEN
   -- Sampled again: the assignment lock above may have waited.
   SELECT * INTO actor FROM app.lock_int001_session(proof);
   IF NOT FOUND THEN RETURN 'unauthenticated'; END IF;
   IF actor.fresh_step_up IS NOT TRUE THEN reason := 'step_up_required';
   -- Without an identifier the lookup would return every grant of the caller.
   ELSIF check_grant IS DISTINCT FROM false AND (p_grant IS NULL OR NOT EXISTS (
     SELECT 1 FROM app.int001_current_grant(proof,p_grant) g
      WHERE g.grant_type='aggregate_export' AND g.purpose_code='AGGREGATE_EXPORT'
        AND g.program_id=scope.program_id
        AND (g.cohort_id IS NULL OR g.cohort_id=scope.cohort_id)
        AND (g.group_id IS NULL OR g.group_id=scope.group_id))) THEN
    reason := 'export_grant_required';
   END IF;
  END IF;
 END IF;
 IF reason IS NOT NULL THEN
  PERFORM m11_private.refuse_export(actor.tenant_id,actor.user_id,actor.active_role,'X',reason);
 END IF;
 RETURN reason;
END $$;
REVOKE ALL ON FUNCTION app.m11_authorize_export(text,text,uuid,uuid,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_authorize_export(text,text,uuid,uuid,boolean) TO qisha_app;

-- The only writer of exports. Everything is decided again here, after the file was rendered.
-- The projection must be the exact text whose digest the report stored; a caller whose replay
-- did not match passes none. The digest of the file is computed from the bytes themselves.
-- Trust limit: the database proves which projection was exported and which bytes were recorded,
-- not that the bytes render that projection. Only the label row is checked; the rendering is
-- trusted to the application, whose role alone may call this function.
CREATE FUNCTION app.m11_commit_export(proof text, csrf text, p_report uuid, p_grant uuid,
  projection text, content bytea) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; export gov.export_request; reason text;
DECLARE label bytea := convert_to(E'"data_label","SYNTHETIC L2"\n','UTF8');
BEGIN
 reason := app.m11_authorize_export(proof,csrf,p_report,p_grant,true);
 IF reason IS NOT NULL THEN RETURN jsonb_build_object('refusal',reason); END IF;
 SELECT * INTO STRICT actor FROM app.lock_int001_session(proof);
 PERFORM 1 FROM measure.calculation_run r JOIN gov.report_snapshot s ON (s.tenant_id,s.run_id)=(r.tenant_id,r.id)
  WHERE (s.tenant_id,s.id)=(actor.tenant_id,p_report) FOR SHARE OF r;
 IF projection IS NULL OR content IS NULL
    OR NOT EXISTS (SELECT 1 FROM gov.report_snapshot s WHERE (s.tenant_id,s.id)=(actor.tenant_id,p_report)
      AND s.projection_sha256=encode(sha256(convert_to(projection,'UTF8')),'hex'))
    OR NOT m11_private.report_is_shown(actor.tenant_id,p_report) THEN
  PERFORM m11_private.refuse_export(actor.tenant_id,actor.user_id,actor.active_role,'X','report_withheld');
  RETURN jsonb_build_object('refusal','report_withheld');
 END IF;
 IF substring(content FROM 1 FOR octet_length(label)) IS DISTINCT FROM label THEN
  RAISE EXCEPTION 'export unavailable' USING ERRCODE='42501';
 END IF;
 INSERT INTO gov.export_request(tenant_id,report_id,grant_id,actor_id,actor_role)
 VALUES(actor.tenant_id,p_report,p_grant,actor.user_id,actor.active_role) RETURNING * INTO export;
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
     resource_type,resource_id,action,outcome,policy_version,reference,justification_ref)
 VALUES(actor.tenant_id,gen_random_uuid()::text,export.requested_at,'export.executed',actor.user_id::text,
     actor.active_role,'R23',p_report::text,'X','succeeded','qisha-access-matrix-1.0.0',
     encode(sha256(content),'hex'),p_grant);
 RETURN jsonb_build_object('id',export.id);
END $$;
REVOKE ALL ON FUNCTION app.m11_commit_export(text,text,uuid,uuid,text,bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_commit_export(text,text,uuid,uuid,text,bytea) TO qisha_app;

-- Metadata only: an M&E officer sees the exports they made in groups they still hold, an
-- institution administrator those of the institution. The ledger is not consulted here: the
-- caller replays each distinct report first and then asks for the rows of those it may show.
--   shown_reports NULL: the first page_size distinct reports by their first export, whether
--     there are that many, and the last export before the final one of them begins.
--   shown_reports given: up to page_size exports of these reports, before before_export.
CREATE FUNCTION app.m11_list_exports(proof text, after_export uuid, before_export uuid,
  page_size integer, shown_reports uuid[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; scope record; institution boolean; allowed jsonb := '[]'; refused boolean := false;
DECLARE visible uuid[]; reports jsonb; boundary uuid;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'export unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN jsonb_build_object('refusal','unauthenticated'); END IF;
 institution := actor.active_role='OrgAdmin' AND EXISTS (
   SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,NULL,NULL,NULL));
 IF NOT institution AND actor.active_role <> 'MEOfficer' THEN
  PERFORM m11_private.refuse_export(actor.tenant_id,actor.user_id,actor.active_role,'R','forbidden');
  RETURN jsonb_build_object('refusal','forbidden');
 END IF;
 IF NOT institution THEN
  FOR scope IN SELECT DISTINCT r.program_id,r.cohort_id,r.group_id FROM gov.export_request x
      JOIN gov.report_snapshot s ON (s.tenant_id,s.id)=(x.tenant_id,x.report_id)
      JOIN measure.calculation_run r ON (r.tenant_id,r.id)=(s.tenant_id,s.run_id)
      WHERE x.tenant_id=actor.tenant_id AND x.actor_id=actor.user_id LOOP
   BEGIN
    PERFORM m11_private.authorize_report_scope(proof,actor.tenant_id,to_jsonb(scope));
    allowed := allowed || jsonb_build_array(to_jsonb(scope));
   EXCEPTION WHEN insufficient_privilege THEN refused := true;
   END;
  END LOOP;
  IF refused AND allowed = '[]' THEN
   PERFORM m11_private.refuse_export(actor.tenant_id,actor.user_id,actor.active_role,'R','export_unavailable');
  END IF;
 END IF;
 -- Reports in scope that are not known to be stale.
 visible := ARRAY(SELECT s.id FROM gov.report_snapshot s
   JOIN measure.calculation_run r ON (r.tenant_id,r.id)=(s.tenant_id,s.run_id)
  WHERE s.tenant_id=actor.tenant_id AND (shown_reports IS NULL OR s.id = ANY (shown_reports))
    AND (institution OR EXISTS (
      SELECT 1 FROM jsonb_to_recordset(allowed) a(program_id uuid,cohort_id uuid,group_id uuid)
       WHERE (a.program_id,a.cohort_id,a.group_id)=(r.program_id,r.cohort_id,r.group_id)))
    AND NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id)));
 IF shown_reports IS NULL THEN
  SELECT coalesce(jsonb_agg(jsonb_build_object('id',f.report_id,'first',f.id) ORDER BY f.id),'[]'::jsonb)
    INTO reports FROM (SELECT d.report_id,d.id FROM (
      SELECT DISTINCT ON (x.report_id) x.report_id,x.id FROM gov.export_request x
       WHERE x.tenant_id=actor.tenant_id AND x.report_id = ANY (visible)
         AND (institution OR x.actor_id=actor.user_id)
         AND (after_export IS NULL OR x.id > after_export)
       ORDER BY x.report_id,x.id) d
     ORDER BY d.id LIMIT page_size) f;
  IF jsonb_array_length(reports) = page_size THEN
   boundary := (reports->(page_size-1)->>'first')::uuid;
  END IF;
  RETURN jsonb_build_object('reports',reports,'more',boundary IS NOT NULL,'last',(
    SELECT x.id FROM gov.export_request x
     WHERE x.tenant_id=actor.tenant_id AND x.report_id = ANY (visible)
       AND (institution OR x.actor_id=actor.user_id)
       AND (after_export IS NULL OR x.id > after_export) AND x.id < boundary
     ORDER BY x.id DESC LIMIT 1));
 END IF;
 RETURN jsonb_build_object('data',(SELECT coalesce(jsonb_agg(jsonb_build_object('id',p.id,
    'report_id',p.report_id,'grant_id',p.grant_id,'at',
    to_char(p.requested_at AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS"Z"'),
    'actor_role',p.actor_role) ORDER BY p.id),'[]'::jsonb)
  FROM (SELECT x.* FROM gov.export_request x
   WHERE x.tenant_id=actor.tenant_id AND x.report_id = ANY (visible)
     AND (institution OR x.actor_id=actor.user_id)
     AND (after_export IS NULL OR x.id > after_export)
     AND (before_export IS NULL OR x.id < before_export)
   ORDER BY x.id LIMIT page_size) p));
END $$;
REVOKE ALL ON FUNCTION app.m11_list_exports(text,uuid,uuid,integer,uuid[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m11_list_exports(text,uuid,uuid,integer,uuid[]) TO qisha_app;
RESET ROLE;
