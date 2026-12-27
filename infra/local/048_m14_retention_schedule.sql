-- Controlled disposable profile: M14 retention schedule proposals (FR-225, GR-008, GR-018).
-- A proposal never takes effect. No period, approval or deletion can be stored here:
-- OPEN-10, OD-11 and OD-22 leave the periods and the approver to an institutional decision.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
SET ROLE qisha_f05_03_owner;

CREATE TABLE gov.retention_schedule (
 tenant_id uuid NOT NULL REFERENCES core.tenant(id),
 id uuid NOT NULL,
 data_category text NOT NULL CHECK (data_category IN (
  'source_record','staging_uncommitted','rejection_receipts','import_diagnostics','idempotency_keys',
  'correction','results','feedback_text','audit','grants','sessions',
  'redaction_review_evidence','recovery_proof_evidence')),
 version integer NOT NULL CHECK (version > 0),
 period interval CONSTRAINT retention_period_undecided CHECK (period IS NULL),
 status text NOT NULL DEFAULT 'proposed' CONSTRAINT retention_never_effective CHECK (status = 'proposed'),
 reason_code text NOT NULL CHECK (reason_code ~ '^[A-Za-z0-9_.-]{1,80}$'),
 reason_note text CHECK (char_length(reason_note) <= 1000),
 drafted_by uuid NOT NULL,
 drafted_at timestamptz NOT NULL,
 key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
 payload_digest bytea NOT NULL CHECK (octet_length(payload_digest) = 32),
 PRIMARY KEY (tenant_id, id),
 UNIQUE (tenant_id, data_category, version),
 UNIQUE (tenant_id, drafted_by, key_digest),
 FOREIGN KEY (tenant_id, drafted_by) REFERENCES core.user_account (tenant_id, id)
);

CREATE FUNCTION gov.reject_retention_schedule_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'Retention schedule history is append-only' USING ERRCODE = '42501';
END $$;
REVOKE ALL ON FUNCTION gov.reject_retention_schedule_change() FROM PUBLIC;
CREATE TRIGGER protect_retention_schedule BEFORE UPDATE OR DELETE ON gov.retention_schedule
 FOR EACH ROW EXECUTE FUNCTION gov.reject_retention_schedule_change();

ALTER TABLE gov.retention_schedule ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.retention_schedule FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_owner ON gov.retention_schedule TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
REVOKE ALL ON gov.retention_schedule FROM PUBLIC, qisha_app;

-- API-RT-01. The route names three of the four roles that can read R01.
-- A refusal is returned, not raised, so that its audit event commits.
CREATE FUNCTION app.m14_list_retention_schedules(proof text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; refusal text;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'retention unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
 IF actor.active_role NOT IN ('OrgAdmin','MEOfficer','ExpertApprover') THEN
  refusal := 'no_rule';
 ELSIF actor.active_role = 'OrgAdmin' AND NOT EXISTS (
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
REVOKE ALL ON FUNCTION app.m14_list_retention_schedules(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m14_list_retention_schedules(text) TO qisha_app;

-- API-RT-02, as the M02 purpose retention_propose: R01 update, OrgAdmin, institution scope,
-- fresh step-up. There is no period argument. The write lock serializes a tenant's proposals.
CREATE FUNCTION app.m14_propose_retention_schedule(proof text, csrf text, idempotency_key uuid,
  category text, reason text, note text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; schedule gov.retention_schedule; refusal text; answer text; replay boolean := false;
DECLARE request_key bytea; request_payload bytea;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'retention unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
 IF actor.csrf_valid IS NOT TRUE THEN
  refusal := 'csrf_rejected'; answer := 'csrf_rejected';
 ELSIF actor.active_role <> 'OrgAdmin' THEN
  refusal := 'no_rule'; answer := 'forbidden';
 ELSIF NOT EXISTS (
   SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,NULL,NULL,NULL)) THEN
  refusal := 'scope_denied'; answer := 'forbidden';
 ELSIF actor.fresh_step_up IS NOT TRUE THEN
  refusal := 'step_up_required'; answer := 'reauth_required';
 END IF;
 IF refusal IS NOT NULL THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,action,outcome,reason_code,policy_version)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'access.decision',
      actor.user_id::text,actor.active_role,'R01','U','denied',refusal,'qisha-access-matrix-1.0.0');
  RETURN jsonb_build_object('code',answer);
 END IF;
 IF idempotency_key IS NULL OR category IS NULL OR category NOT IN (
     'source_record','staging_uncommitted','rejection_receipts','import_diagnostics','idempotency_keys',
     'correction','results','feedback_text','audit','grants','sessions',
     'redaction_review_evidence','recovery_proof_evidence')
    OR reason IS NULL OR reason !~ '^[A-Za-z0-9_.-]{1,80}$' OR char_length(note) > 1000 THEN
  RETURN jsonb_build_object('code','validation_failed');
 END IF;

 request_key := sha256(convert_to(idempotency_key::text,'UTF8'));
 request_payload := sha256(convert_to(jsonb_build_array(
   'POST /api/v1/retention-schedules',category,reason,note)::text,'UTF8'));
 SELECT * INTO schedule FROM gov.retention_schedule s
  WHERE s.tenant_id = actor.tenant_id AND s.drafted_by = actor.user_id AND s.key_digest = request_key;
 IF FOUND THEN
  IF schedule.payload_digest <> request_payload THEN
   RETURN jsonb_build_object('code','idempotency_key_reused');
  END IF;
  replay := true;
 ELSE
  INSERT INTO gov.retention_schedule(tenant_id,id,data_category,version,reason_code,reason_note,
      drafted_by,drafted_at,key_digest,payload_digest)
  SELECT actor.tenant_id,gen_random_uuid(),category,coalesce(max(s.version),0)+1,reason,note,
      actor.user_id,clock_timestamp(),request_key,request_payload
    FROM gov.retention_schedule s WHERE s.tenant_id = actor.tenant_id AND s.data_category = category
  RETURNING * INTO schedule;
 END IF;
 -- The note and code stay in the schedule; the event only refers to them.
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
     resource_type,resource_id,action,outcome,policy_version,justification_ref)
 VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),
     CASE WHEN replay THEN 'access.decision' ELSE 'retention.proposed' END,
     actor.user_id::text,actor.active_role,'R01',schedule.id::text,'U',
     CASE WHEN replay THEN 'permitted' ELSE 'succeeded' END,'qisha-access-matrix-1.0.0',schedule.id);
 RETURN jsonb_build_object('replayed',replay,'schedule',jsonb_build_object('id',schedule.id,
   'data_category',schedule.data_category,'period',schedule.period,'status',schedule.status,
   'version',schedule.version));
END $$;
REVOKE ALL ON FUNCTION app.m14_propose_retention_schedule(text,text,uuid,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m14_propose_retention_schedule(text,text,uuid,text,text,text) TO qisha_app;

RESET ROLE;
