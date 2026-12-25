-- Controlled disposable profile: trainee account binding (API-A-02, C-AUTH-04) and the
-- trainee's own Passport (API-PP-01, FR-030, FR-031), derived on request from committed runs.
-- No Passport, competency decision or certificate is stored here.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
CREATE SCHEMA passport AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

-- One account per trainee-in-program and one trainee-in-program per account.
CREATE TABLE core.trainee_account (
 tenant_id uuid NOT NULL,
 user_id uuid NOT NULL,
 program_id uuid NOT NULL,
 trainee_in_program_id uuid NOT NULL,
 login_handle text NOT NULL CHECK (login_handle ~ '^[A-Za-z0-9._-]{3,64}$'),
 created_by uuid NOT NULL,
 created_at timestamptz NOT NULL,
 key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
 payload_digest bytea NOT NULL CHECK (octet_length(payload_digest) = 32),
 PRIMARY KEY (tenant_id, user_id),
 UNIQUE (tenant_id, program_id, trainee_in_program_id),
 UNIQUE (tenant_id, login_handle),
 UNIQUE (tenant_id, created_by, key_digest),
 FOREIGN KEY (tenant_id, user_id) REFERENCES core.user_account (tenant_id, id),
 FOREIGN KEY (tenant_id, created_by) REFERENCES core.user_account (tenant_id, id),
 FOREIGN KEY (tenant_id, program_id, trainee_in_program_id)
  REFERENCES core.trainee_in_program (tenant_id, program_id, id)
);

CREATE FUNCTION passport.reject_account_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'Trainee account bindings are append-only' USING ERRCODE = '42501';
END $$;
REVOKE ALL ON FUNCTION passport.reject_account_change() FROM PUBLIC;
CREATE TRIGGER protect_trainee_account BEFORE UPDATE OR DELETE ON core.trainee_account
 FOR EACH ROW EXECUTE FUNCTION passport.reject_account_change();

ALTER TABLE core.trainee_account ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.trainee_account FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_owner ON core.trainee_account TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
REVOKE ALL ON core.trainee_account FROM PUBLIC, qisha_app;
CREATE POLICY account_binding_reader ON core.trainee_in_program FOR SELECT TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant());

-- API-A-02 for kind=trainee: R02 create, OrgAdmin, institution scope. The account has no
-- role, credential, name or contact. A refusal is returned so that its audit event commits.
CREATE FUNCTION app.m01_create_trainee_account(proof text, csrf text, idempotency_key uuid,
  handle text, trainee uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; account core.trainee_account; refusal text; programs uuid[]; replay boolean := false;
DECLARE request_key bytea; request_payload bytea; is_active boolean;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'account unavailable' USING ERRCODE='42501'; END IF;
 -- The write lock serializes a tenant's account commands.
 SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
 IF actor.csrf_valid IS NOT TRUE THEN refusal := 'csrf_rejected';
 ELSIF actor.active_role <> 'OrgAdmin' THEN refusal := 'no_rule';
 ELSIF NOT EXISTS (
   SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,NULL,NULL,NULL)) THEN
  refusal := 'scope_denied';
 END IF;
 IF refusal IS NOT NULL THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,action,outcome,reason_code,policy_version)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'access.decision',
      actor.user_id::text,actor.active_role,'R02','C','denied',refusal,'qisha-access-matrix-1.0.0');
  RETURN jsonb_build_object('code',CASE refusal WHEN 'csrf_rejected' THEN refusal ELSE 'forbidden' END);
 END IF;
 IF idempotency_key IS NULL OR trainee IS NULL OR handle IS NULL
    OR handle !~ '^[A-Za-z0-9._-]{3,64}$' THEN
  RETURN jsonb_build_object('code','validation_failed');
 END IF;

 request_key := sha256(convert_to(idempotency_key::text,'UTF8'));
 request_payload := sha256(convert_to(jsonb_build_array(
   'POST /api/v1/users','trainee',handle,trainee)::text,'UTF8'));
 SELECT * INTO account FROM core.trainee_account a
  WHERE a.tenant_id = actor.tenant_id AND a.created_by = actor.user_id AND a.key_digest = request_key;
 IF FOUND THEN
  IF account.payload_digest <> request_payload THEN
   RETURN jsonb_build_object('code','idempotency_key_reused');
  END IF;
  replay := true;
 ELSE
  -- The contract has no 404 here: an unknown, foreign or ambiguous trainee is one answer.
  SELECT array_agg(t.program_id) INTO programs FROM core.trainee_in_program t
   WHERE t.tenant_id = actor.tenant_id AND t.id = trainee;
  IF cardinality(programs) IS DISTINCT FROM 1 THEN
   RETURN jsonb_build_object('code','validation_failed');
  END IF;
  IF EXISTS (SELECT 1 FROM core.trainee_account a WHERE a.tenant_id = actor.tenant_id
      AND (a.login_handle = handle
           OR (a.program_id, a.trainee_in_program_id) = (programs[1], trainee))) THEN
   RETURN jsonb_build_object('code','state_conflict');
  END IF;
  INSERT INTO core.user_account(tenant_id,id,auth_epoch,active)
  VALUES(actor.tenant_id,gen_random_uuid(),1,true) RETURNING id INTO account.user_id;
  INSERT INTO core.trainee_account(tenant_id,user_id,program_id,trainee_in_program_id,login_handle,
      created_by,created_at,key_digest,payload_digest)
  VALUES(actor.tenant_id,account.user_id,programs[1],trainee,handle,
      actor.user_id,clock_timestamp(),request_key,request_payload)
  RETURNING * INTO account;
 END IF;
 INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
     resource_type,resource_id,action,outcome,policy_version)
 VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),
     CASE WHEN replay THEN 'access.decision' ELSE 'user.created' END,
     actor.user_id::text,actor.active_role,'R02',account.user_id::text,'C',
     CASE WHEN replay THEN 'permitted' ELSE 'succeeded' END,'qisha-access-matrix-1.0.0');
 SELECT u.active INTO is_active FROM core.user_account u
  WHERE u.tenant_id = account.tenant_id AND u.id = account.user_id;
 RETURN jsonb_build_object('replayed',replay,'user',jsonb_build_object(
   'id',account.user_id,'kind','trainee','login_handle',account.login_handle,
   'status',CASE WHEN is_active THEN 'active' ELSE 'disabled' END,
   'trainee_in_program_id',account.trainee_in_program_id));
END $$;
REVOKE ALL ON FUNCTION app.m01_create_trainee_account(text,text,uuid,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m01_create_trainee_account(text,text,uuid,text,uuid) TO qisha_app;

-- A run manifest encodes a mapping as ["dict", [[key, value], ...]].
CREATE FUNCTION passport.manifest_field(node jsonb, field text) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
 SELECT pair->1 FROM jsonb_array_elements(CASE WHEN node->>0 = 'dict' THEN node->1 END) pair
  WHERE pair->>0 = field
$$;
REVOKE ALL ON FUNCTION passport.manifest_field(jsonb,text) FROM PUBLIC;

-- NULL when the value is not a decimal that the measurement engine accepts.
CREATE FUNCTION passport.exact_decimal(value jsonb, separator text) RETURNS numeric
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
 SELECT CASE WHEN plain ~ '^[+-]?[0-9]+(\.[0-9]+)?$' THEN plain::numeric END
   -- Only the declared separator or the Arabic one becomes a point; any other mark fails.
   FROM (SELECT translate(value #>> '{}',
      U&'\0660\0661\0662\0663\0664\0665\0666\0667\0668\0669\06F0\06F1\06F2\06F3\06F4\06F5\06F6\06F7\06F8\06F9'
        || U&'\066B.,',
      '01234567890123456789.' || CASE separator WHEN '.' THEN '.!' WHEN ',' THEN '!.' ELSE '!!' END) AS plain
     WHERE jsonb_typeof(value) IN ('string','number')) source
$$;
REVOKE ALL ON FUNCTION passport.exact_decimal(jsonb,text) FROM PUBLIC;

-- ExactValue in percentage points: a reduced fraction, displayed half away from zero.
CREATE FUNCTION passport.exact_pp(numerator numeric, denominator numeric) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
 WITH whole AS (
  SELECT trim_scale(numerator * factor) AS n, trim_scale(denominator * factor) AS d
    FROM (SELECT ('1e' || greatest(scale(numerator),scale(denominator)))::numeric AS factor) scaled
 ), reduced AS (
  SELECT div(n, gcd(n,d)) AS n, div(d, gcd(n,d)) AS d FROM whole
 ), shown AS (
  SELECT n, d, div(200 * abs(n) + d, 2 * d) AS hundredths FROM reduced
 ), text_form AS (
  SELECT n, d, hundredths, div(hundredths,100) || '.' || lpad(mod(hundredths,100)::text,2,'0') AS digits FROM shown
 )
 SELECT jsonb_build_object('state','available','unit','pp',
   'exact', n || CASE WHEN d = 1 THEN '' ELSE '/' || d END,
   'display', CASE WHEN n < 0 AND hundredths > 0 THEN '-' ELSE '' END || digits,
   'display_text', CASE WHEN hundredths = 0 THEN '' WHEN n < 0 THEN '-' ELSE '+' END || digits || ' pp')
 FROM text_form
$$;
REVOKE ALL ON FUNCTION passport.exact_pp(numeric,numeric) FROM PUBLIC;

-- One person's selected attempts, by the rules of the retained engines /1 to /3 (BR-010 to
-- BR-014, BR-028). Any other engine or input form is unsupported and gives no value.
CREATE FUNCTION passport.member_evidence(payload text, subject text)
RETURNS TABLE (supported boolean, pre numeric, pre_reason text, post numeric, post_reason text,
  low numeric, high numeric, target numeric, target_reason text)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
 WITH manifest AS (SELECT payload::jsonb AS m), pinned AS (
  SELECT passport.manifest_field(m,'engine_version') #>> '{}' AS engine,
         passport.manifest_field(m,'eligible')->1 AS eligible,
         passport.manifest_field(m,'observations')->1 AS observations,
         passport.exact_decimal(passport.manifest_field(m,'bounds')->1->0,'.') AS low,
         passport.exact_decimal(passport.manifest_field(m,'bounds')->1->1,'.') AS high,
         coalesce(passport.manifest_field(m,'target'),'null') AS target,
         passport.manifest_field(passport.manifest_field(m,'applicability'),subject) AS applies,
         coalesce(passport.manifest_field(m,'universal_applicability') = 'true',false) AS universal,
         (passport.manifest_field(m,'policy_approved_at')->>1)::timestamptz AS policy_approved_at
    FROM manifest
 ), result AS (
  SELECT passport.manifest_field(o,'member') #>> '{}' AS member,
         passport.manifest_field(o,'occasion') #>> '{}' AS occasion,
         passport.exact_decimal(passport.manifest_field(o,'score'),
           coalesce(passport.manifest_field(o,'separator') #>> '{}','.')) AS score,
         (passport.manifest_field(o,'assessed_at')->>1)::timestamptz AS assessed_at,
         coalesce((passport.manifest_field(o,'attempt_seq') #>> '{}')::bigint,1) AS attempt_seq,
         passport.manifest_field(o,'value_kind') #>> '{}' AS value_kind
    FROM pinned, jsonb_array_elements(pinned.observations) o
   WHERE passport.manifest_field(o,'status') = '"accepted"'
     AND passport.manifest_field(o,'occasion') IN ('"pre"','"post"')
     AND passport.manifest_field(o,'score') <> 'null'
     AND pinned.eligible ? (passport.manifest_field(o,'member') #>> '{}')
 ), policy AS (
  -- Approval counts only when it precedes the first result of the whole scope.
  SELECT coalesce((SELECT p.policy_approved_at FROM pinned p)
                  < (SELECT min(r.assessed_at) FROM result r),false) AS effective
 ), attempt AS (
  SELECT r.occasion, r.score, dense_rank() OVER chronological AS position
    FROM result r, pinned p WHERE r.member = subject AND r.score BETWEEN p.low AND p.high
  WINDOW chronological AS (PARTITION BY r.occasion ORDER BY r.assessed_at, r.attempt_seq)
 ), judged AS (
  SELECT a.occasion, min(a.score) FILTER (WHERE a.position = 1) AS score,
         CASE WHEN max(a.position) > 1 AND NOT policy.effective THEN 'EX-NO-POLICY-MULTI-ATTEMPT'
              WHEN count(DISTINCT a.score) FILTER (WHERE a.position = 1) > 1
               THEN 'EX-ATTEMPT-TIE-SUSPENDED' END AS reason
    FROM attempt a, policy GROUP BY a.occasion, policy.effective
 ), chosen AS (
  SELECT expected.occasion, CASE WHEN j.reason IS NULL THEN j.score END AS score,
         CASE WHEN j.occasion IS NOT NULL THEN j.reason
              WHEN EXISTS (SELECT 1 FROM result r WHERE r.member = subject
                           AND r.occasion = expected.occasion) THEN 'EX-INVALID-RANGE'
              ELSE expected.missing END AS reason
    FROM (VALUES ('pre','EX-MISSING-PRE'),('post','EX-MISSING-POST')) expected(occasion,missing)
    LEFT JOIN judged j ON j.occasion = expected.occasion
 )
 SELECT coalesce(p.engine IN ('S1-BL-026/1','S1-BL-026/2','S1-BL-026/3') AND p.high > p.low
          AND (p.target = 'null' OR passport.exact_decimal(p.target,'.') IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM result r WHERE r.member = subject
             AND (r.score IS NULL OR r.assessed_at IS NULL OR r.value_kind IS NOT NULL)),false),
        a.score, a.reason, b.score, b.reason, p.low, p.high, passport.exact_decimal(p.target,'.'),
        CASE WHEN p.target = 'null' THEN 'NO_APPROVED_TARGET'
             WHEN p.applies IS NULL AND NOT p.universal THEN 'EX-APPLICABILITY-MISSING'
             WHEN p.applies <> 'true' THEN 'EX-APPLICABILITY-INVALID' END
   FROM pinned p, chosen a, chosen b WHERE a.occasion = 'pre' AND b.occasion = 'post'
$$;
REVOKE ALL ON FUNCTION passport.member_evidence(text,text) FROM PUBLIC;

-- W04-02 section 16: seven separate rows for each trainee and measured skill version.
-- The latest run that measured the trainee is the source; an older one never stands in for it.
-- The roster and batch rows are visible only through the exact-transaction read context.
CREATE VIEW passport.passport_dimension_v AS
WITH source AS (
 SELECT DISTINCT ON (r.tenant_id,r.program_id,member.trainee_id,skill.id)
        r.tenant_id, r.program_id, member.trainee_id AS trainee_in_program_id,
        skill.id AS skill_version_id, r.id AS run_id, r.snapshot_payload,
        encode(sha256(convert_to(r.snapshot_payload,'UTF8')),'hex') = r.input_manifest_sha256 AS intact,
        EXISTS (SELECT 1 FROM measure.result_status_event e
                 WHERE (e.tenant_id,e.run_id) = (r.tenant_id,r.id)) AS stale
   FROM measure.calculation_run r
   JOIN core.roster_version roster ON (roster.tenant_id,roster.program_id,roster.id)
        = (r.tenant_id,r.program_id,r.roster_version_id) AND roster.frozen_at IS NOT NULL
   JOIN core.roster_membership member ON (member.tenant_id,member.program_id,member.roster_id)
        = (r.tenant_id,r.program_id,r.roster_version_id) AND member.eligible
   JOIN "import".import_batch batch ON (batch.tenant_id,batch.id) = (r.tenant_id,r.batch_id)
        AND batch.state = 'committed'
   CROSS JOIN LATERAL (SELECT r.snapshot_payload::jsonb AS m) manifest
   CROSS JOIN LATERAL (SELECT passport.manifest_field(passport.manifest_field(
        passport.manifest_field(m,'versions'),'definitions'),'skills') AS reference) pinned
   JOIN defs.skill_version skill ON skill.tenant_id = r.tenant_id AND skill.program_id = r.program_id
        AND skill.kind = 'skills' AND skill.status IN ('approved','retired')
        AND skill.id::text = passport.manifest_field(pinned.reference,'id') #>> '{}'
        AND skill.content_sha256 = passport.manifest_field(pinned.reference,'sha256') #>> '{}'
  WHERE passport.manifest_field(m,'eligible')->1 ? member.trainee_id::text
  ORDER BY r.tenant_id,r.program_id,member.trainee_id,skill.id,r.finished_at DESC,r.id DESC
), judged AS (
 SELECT s.*, e.*,
        CASE WHEN s.stale THEN 'stale' WHEN NOT s.intact THEN 'CALCULATION_FAILED' END AS run_reason,
        NOT s.stale AND s.intact AND e.supported AS usable
   FROM source s CROSS JOIN LATERAL passport.member_evidence(
        s.snapshot_payload, s.trainee_in_program_id::text) e
)
SELECT j.tenant_id, j.program_id, j.trainee_in_program_id, j.skill_version_id, d.position, d.dimension,
       d.status, d.value, d.reason_code,
       CASE WHEN d.measured THEN j.run_id END AS source_run_id,
       d.measured AND j.stale AS needs_re_review
  FROM judged j CROSS JOIN LATERAL (VALUES
   (1,'attendance','unassessed',NULL::jsonb,'NO_APPROVED_SOURCE',false),
   (2,'completion','unassessed',NULL,'NO_APPROVED_SOURCE',false),
   (3,'learning_improvement',
    CASE WHEN j.usable AND j.pre IS NOT NULL AND j.post IS NOT NULL THEN 'available' ELSE 'unavailable' END,
    CASE WHEN j.usable AND j.pre IS NOT NULL AND j.post IS NOT NULL
          THEN passport.exact_pp(100 * (j.post - j.pre), j.high - j.low)
         WHEN j.run_reason IS NULL AND NOT j.supported THEN jsonb_build_object('state','withheld') END,
    CASE WHEN j.usable THEN coalesce(j.post_reason,j.pre_reason) ELSE j.run_reason END,true),
   (4,'threshold_attainment',
    CASE WHEN NOT j.usable OR j.target_reason IS NOT NULL OR j.post IS NULL THEN 'unavailable'
         WHEN 100 * (j.post - j.low) >= j.target * (j.high - j.low) THEN 'attained'
         ELSE 'not_attained' END,
    NULL,
    CASE WHEN j.usable THEN coalesce(j.post_reason,j.target_reason) ELSE j.run_reason END,true),
   (5,'evidence_sufficiency',
    CASE WHEN NOT j.usable THEN 'unassessed'
         WHEN j.post IS NOT NULL AND j.target_reason IS NULL THEN 'sufficient'
         WHEN j.post IS NOT NULL OR j.pre IS NOT NULL THEN 'partial'
         ELSE 'insufficient' END,
    NULL,
    CASE WHEN j.usable THEN coalesce(j.post_reason,j.target_reason) ELSE j.run_reason END,true),
   (6,'reviewed_practical_competency','unassessed',NULL,NULL,false),
   (7,'institutional_certification','external_not_recorded',NULL,NULL,false)
  ) d(position,dimension,status,value,reason_code,measured);
REVOKE ALL ON passport.passport_dimension_v FROM PUBLIC, qisha_app;

-- API-PP-01, R20 read in own scope (projection P-OWN). The trainee and program come only from
-- the account binding. The minimum-cell rule governs aggregates; this answer holds none.
-- The contract audits non-owner views, so a permitted own read adds no event.
CREATE FUNCTION app.m10_own_passport(proof text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; own core.trainee_account; refusal text; answer jsonb;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'passport unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
 IF actor.active_role <> 'Trainee' THEN refusal := 'no_rule';
 ELSE
  SELECT * INTO own FROM core.trainee_account a
   WHERE a.tenant_id = actor.tenant_id AND a.user_id = actor.user_id;
  IF NOT FOUND OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(
      actor.tenant_id,actor.session_id,own.program_id,NULL,NULL)) THEN
   refusal := 'scope_denied';
  END IF;
 END IF;
 IF refusal IS NOT NULL THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,
      resource_type,action,outcome,reason_code,policy_version)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'access.decision',
      actor.user_id::text,actor.active_role,'R20','R','denied',refusal,'qisha-access-matrix-1.0.0');
  RETURN jsonb_build_object('code','forbidden');
 END IF;

 DELETE FROM measure.aggregate_read_context c
  WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
 INSERT INTO measure.aggregate_read_context
 SELECT pg_backend_pid(),txid_current(),r.tenant_id,r.program_id,r.roster_version_id,r.batch_id,r.id
   FROM measure.calculation_run r
  WHERE r.tenant_id = own.tenant_id AND r.program_id = own.program_id
    AND strpos(r.snapshot_payload,own.trainee_in_program_id::text) > 0;
 -- Wait for a concurrent stale marker here, so that the next statement sees it.
 PERFORM 1 FROM measure.calculation_run r
  WHERE r.tenant_id = own.tenant_id AND r.id IN (
   SELECT c.run_id FROM measure.aggregate_read_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current())
  ORDER BY r.id FOR SHARE;
 SELECT jsonb_build_object('trainee_pseudo_id',t.pseudo_id,
   'program',jsonb_strip_nulls(jsonb_build_object('id',p.id,'title_ar',p.title_ar,'title_en',p.title_en)),
   'skills',coalesce((
    SELECT jsonb_agg(jsonb_build_object('skill_version_id',s.id,
      'skill_label',jsonb_strip_nulls(jsonb_build_object('ar',s.content->>'title_ar','en',s.content->>'title_en')),
      'dimensions',v.dimensions) ORDER BY s.namespace COLLATE "C",s.code COLLATE "C",s.def_version COLLATE "C",s.id)
    FROM (SELECT d.skill_version_id, jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
            'dimension',d.dimension,'status',d.status,'value',d.value,'source_ref',d.source_run_id,
            'needs_re_review',d.needs_re_review,'reason_code',d.reason_code)) ORDER BY d.position) AS dimensions
            FROM passport.passport_dimension_v d
           WHERE d.tenant_id = own.tenant_id AND d.program_id = own.program_id
             AND d.trainee_in_program_id = own.trainee_in_program_id
           GROUP BY d.skill_version_id) v
    JOIN defs.skill_version s ON s.tenant_id = own.tenant_id AND s.id = v.skill_version_id),'[]'::jsonb))
  INTO answer
  FROM core.trainee_in_program t JOIN core.program p ON (p.tenant_id,p.id) = (t.tenant_id,t.program_id)
  WHERE t.tenant_id = own.tenant_id AND t.program_id = own.program_id AND t.id = own.trainee_in_program_id;
 DELETE FROM measure.aggregate_read_context c
  WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
 IF answer IS NULL THEN RAISE EXCEPTION 'passport unavailable'; END IF;
 RETURN answer;
END $$;
REVOKE ALL ON FUNCTION app.m10_own_passport(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m10_own_passport(text) TO qisha_app;

RESET ROLE;
