-- PR51: API-RT-01 reads R01 at institution scope for each of its roles (W04-04 matrix: R:I).
-- Disposable profile only. Requires 048.
--
-- 048 checked the scope of the institution administrator only, so an ME officer or Expert assigned
-- to one program read the schedules of the whole institution.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
CREATE OR REPLACE FUNCTION app.m14_list_retention_schedules(proof text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; refusal text;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'retention unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
 IF actor.active_role NOT IN ('OrgAdmin','MEOfficer','ExpertApprover') THEN
  refusal := 'no_rule';
 ELSIF NOT EXISTS (
   SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,NULL,NULL,NULL)) THEN
  refusal := 'scope_denied';
 END IF;
 IF refusal IS NOT NULL THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,action,outcome,reason_code,policy_version)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'access.decision',
      actor.user_id::text,actor.active_role,'R01','R','denied',refusal,'qisha-access-matrix-1.0.0');
  RETURN jsonb_build_object('code','forbidden');
 END IF;
 RETURN jsonb_build_object('data',(
  SELECT coalesce(jsonb_agg(jsonb_build_object('id',s.id,'data_category',s.data_category,
     'period',s.period,'status',s.status,'version',s.version) ORDER BY s.data_category COLLATE "C"),'[]'::jsonb)
    FROM (SELECT DISTINCT ON (r.data_category) r.* FROM gov.retention_schedule r
           WHERE r.tenant_id = actor.tenant_id ORDER BY r.data_category, r.version DESC) s));
END $$;
RESET ROLE;
