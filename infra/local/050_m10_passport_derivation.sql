-- Controlled disposable profile: trainee account binding (API-A-02, C-AUTH-04) and the
-- trainee's own Passport (API-PP-01, FR-030, FR-031), derived on request from committed runs.
-- No Passport, competency decision or certificate is stored here.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
CREATE SCHEMA passport AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

-- M01 storage. One account per trainee-in-program and one trainee-in-program per account.
-- PDG-09 refuses a phone number, so a handle of seven or more digits needs a letter.
CREATE TABLE core.trainee_account (
 tenant_id uuid NOT NULL,
 user_id uuid NOT NULL,
 program_id uuid NOT NULL,
 trainee_in_program_id uuid NOT NULL,
 login_handle text NOT NULL CHECK (login_handle ~ '^[A-Za-z0-9._-]{3,64}$'
  AND login_handle !~ '^[._-]*([0-9][._-]*){7,}$'),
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

CREATE FUNCTION core.reject_trainee_account_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'Trainee account bindings are append-only' USING ERRCODE = '42501';
END $$;
REVOKE ALL ON FUNCTION core.reject_trainee_account_change() FROM PUBLIC;
CREATE TRIGGER protect_trainee_account BEFORE UPDATE OR DELETE ON core.trainee_account
 FOR EACH ROW EXECUTE FUNCTION core.reject_trainee_account_change();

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
    OR handle !~ '^[A-Za-z0-9._-]{3,64}$' OR handle ~ '^[._-]*([0-9][._-]*){7,}$' THEN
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
-- Closed to the application: the contract names no way to correct a wrong binding.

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

-- NULL when the value is not an encoded timestamp.
CREATE FUNCTION passport.manifest_instant(node jsonb) RETURNS timestamptz
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
 SELECT CASE WHEN pg_input_is_valid(node->>1,'timestamp with time zone') THEN (node->>1)::timestamptz END
$$;
REVOKE ALL ON FUNCTION passport.manifest_instant(jsonb) FROM PUBLIC;

-- One person's selected attempts, by the rules of the retained engines /1 to /3 (BR-010 to
-- BR-014, BR-028). Any other engine or input form is unsupported and gives no value.
-- Of the other people in the run only the assessment times are read, because BR-010 needs the
-- first result of the whole scope. A malformed one leaves the attempt policy unproven.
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
         passport.manifest_instant(passport.manifest_field(m,'policy_approved_at')) AS policy_approved_at
    FROM manifest
 ), counted AS (
  SELECT o, passport.manifest_instant(passport.manifest_field(o,'assessed_at')) AS assessed_at,
         passport.manifest_field(o,'member') #>> '{}' = subject AS is_own
    FROM pinned, jsonb_array_elements(pinned.observations) o
   WHERE passport.manifest_field(o,'status') = '"accepted"'
     AND passport.manifest_field(o,'occasion') IN ('"pre"','"post"')
     AND passport.manifest_field(o,'score') <> 'null'
     AND pinned.eligible ? (passport.manifest_field(o,'member') #>> '{}')
 ), result AS (
  SELECT passport.manifest_field(o,'occasion') #>> '{}' AS occasion,
         passport.exact_decimal(passport.manifest_field(o,'score'),
           coalesce(passport.manifest_field(o,'separator') #>> '{}','.')) AS score,
         assessed_at, attempt.seq AS attempt_seq,
         passport.manifest_field(o,'value_kind') #>> '{}' AS value_kind
    FROM counted CROSS JOIN LATERAL (
     SELECT CASE WHEN sequence IS NULL THEN 1 WHEN sequence ~ '^[0-9]{1,10}$' THEN sequence::bigint END AS seq
       FROM (SELECT passport.manifest_field(o,'attempt_seq') #>> '{}' AS sequence) raw) attempt
   WHERE is_own
 ), policy AS (
  -- Approval counts only when it precedes the first result of the whole scope.
  SELECT coalesce((SELECT p.policy_approved_at FROM pinned p) < min(c.assessed_at)
                  AND bool_and(c.assessed_at IS NOT NULL),false) AS effective
    FROM counted c
 ), attempt AS (
  SELECT r.occasion, r.score, dense_rank() OVER chronological AS position
    FROM result r, pinned p WHERE r.score BETWEEN p.low AND p.high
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
              WHEN EXISTS (SELECT 1 FROM result r WHERE r.occasion = expected.occasion) THEN 'EX-INVALID-RANGE'
              ELSE expected.missing END AS reason
    FROM (VALUES ('pre','EX-MISSING-PRE'),('post','EX-MISSING-POST')) expected(occasion,missing)
    LEFT JOIN judged j ON j.occasion = expected.occasion
 )
 SELECT coalesce(p.engine IN ('S1-BL-026/1','S1-BL-026/2','S1-BL-026/3') AND p.high > p.low
          AND (p.target = 'null' OR passport.exact_decimal(p.target,'.') IS NOT NULL)
          AND NOT EXISTS (SELECT 1 FROM result r WHERE r.score IS NULL
             OR r.assessed_at IS NULL OR r.attempt_seq IS NULL OR r.value_kind IS NOT NULL),false),
        a.score, a.reason, b.score, b.reason, p.low, p.high, passport.exact_decimal(p.target,'.'),
        CASE WHEN p.target = 'null' THEN 'NO_APPROVED_TARGET'
             WHEN p.applies IS NULL AND NOT p.universal THEN 'EX-APPLICABILITY-MISSING'
             WHEN p.applies <> 'true' THEN 'EX-APPLICABILITY-INVALID' END
   FROM pinned p, chosen a, chosen b WHERE a.occasion = 'pre' AND b.occasion = 'post'
$$;
REVOKE ALL ON FUNCTION passport.member_evidence(text,text) FROM PUBLIC;

-- W04-02 section 16 (a view or a function computed on request): seven separate rows for each
-- skill version that a run measured for one trainee. The trainee is a parameter, so no other
-- person's result is ever evaluated.
--
-- Supersession (W04-06 section 6.1) uses what is recorded. A run pins one committed batch, and the
-- batch pins the scope and version set, so the runs of a batch are one lineage and its last run is
-- the only one that counts. A stale or failed last run shows no value.
--
-- FAIL-CLOSED CONDITION (BR-072). Main records no lineage between batches (reimport_of marks only
-- a discarded duplicate), so a second import may be a correction: it can change a score, drop an
-- attempt or a row, renumber an attempt, name a new occurrence or skill, or change to raw units.
-- Nothing recorded tells which. A value is therefore shown only when no other committed batch,
-- calculated or not, can bear on this trainee and result. A batch is excluded only when the
-- records prove one of these:
--  1. it names a known roster, and that roster does not hold the trainee, eligible or not; or
--  2. it names another skill (namespace and code) or raw units, AND another instrument (namespace
--     and code), AND no occurrence of the shown batch. Whatever it does not name is not proof.
-- Otherwise the three measured dimensions stay, without value or source, as stale and
-- needs_re_review. Independent later evidence for the same skill or instrument is withheld too.
--
-- REMAINING GAP, owner PR51: a correction that changes the skill (or uses raw units), the
-- instrument and every occurrence together has the same records as an unrelated assessment, so it
-- is not detected. The missing record is a link from the correcting batch, or observation, to the
-- one it corrects. The rule above may be relaxed only when such recorded lineage separates or
-- orders every batch that it does not exclude.
-- Also owner PR51: no production code calls mark_run_stale, so today a stale marker is written
-- only by tests. This rule does not depend on it.
--
-- needs_re_review is also set while the last run is stale, and stays set once a recomputation
-- changed the exact result: no record of a completed re-review exists.
--
-- Roster rows are visible only through the exact-transaction read context. Committed batches need
-- their own policy, because a possible correction counts before anything names it. Only definer
-- functions run as this role. Without the policy no run is visible, so nothing is released.
CREATE POLICY passport_batch_reader ON "import".import_batch FOR SELECT TO qisha_f05_03_owner
 USING (session_user = 'qisha_app' AND state = 'committed' AND tenant_id = app.current_tenant());
CREATE FUNCTION passport.passport_dimension_v(owner_tenant uuid, owner_program uuid, subject uuid)
RETURNS TABLE (skill_version_id uuid, ordinal integer, dimension text, status text, value jsonb,
  reason_code text, source_run_id uuid, needs_re_review boolean)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
WITH run AS (
 SELECT r.tenant_id, r.program_id, r.batch_id, r.id, r.finished_at,
        r.snapshot_payload, r.snapshot_payload::jsonb AS m,
        encode(sha256(convert_to(r.snapshot_payload,'UTF8')),'hex') = r.input_manifest_sha256 AS intact,
        EXISTS (SELECT 1 FROM measure.result_status_event e
                 WHERE (e.tenant_id,e.run_id) = (r.tenant_id,r.id)) AS stale,
        row_number() OVER (PARTITION BY r.batch_id
                           ORDER BY r.finished_at DESC,r.id DESC) = 1 AS is_last
   FROM measure.calculation_run r
   JOIN core.roster_version roster ON (roster.tenant_id,roster.program_id,roster.id)
        = (r.tenant_id,r.program_id,r.roster_version_id) AND roster.frozen_at IS NOT NULL
   JOIN core.roster_membership member ON (member.tenant_id,member.program_id,member.roster_id)
        = (r.tenant_id,r.program_id,r.roster_version_id) AND member.eligible
   JOIN "import".import_batch batch ON (batch.tenant_id,batch.id) = (r.tenant_id,r.batch_id)
        AND batch.state = 'committed'
  WHERE r.tenant_id = owner_tenant AND r.program_id = owner_program AND member.trainee_id = subject
), judged AS (
 SELECT run.*, skill.id AS skill_id, skill.namespace, skill.code,
        e.pre, e.pre_reason, e.post, e.post_reason, e.low, e.high,
        e.target, e.target_reason, run.intact AND e.supported AS usable,
        passport.manifest_field(run.m,'eligible')->1 ? subject::text AS eligible
   FROM run
   CROSS JOIN LATERAL (SELECT passport.manifest_field(passport.manifest_field(
        passport.manifest_field(run.m,'versions'),'definitions'),'skills') AS reference) pinned
   JOIN defs.skill_version skill ON skill.tenant_id = run.tenant_id AND skill.program_id = run.program_id
        AND skill.kind = 'skills' AND skill.status IN ('approved','retired')
        AND skill.id::text = passport.manifest_field(pinned.reference,'id') #>> '{}'
        AND skill.content_sha256 = passport.manifest_field(pinned.reference,'sha256') #>> '{}'
   CROSS JOIN LATERAL passport.member_evidence(run.snapshot_payload,subject::text) e
), measured AS (
 SELECT j.*, d.*
   FROM judged j CROSS JOIN LATERAL (
    SELECT j.usable AND j.eligible AS sound,
           CASE WHEN NOT j.usable THEN 'CALCULATION_FAILED'
                WHEN NOT j.eligible THEN 'EX-NOT-ELIGIBLE' END AS run_reason
   ) state CROSS JOIN LATERAL (VALUES
    (3,'learning_improvement',
     CASE WHEN state.sound AND j.pre IS NOT NULL AND j.post IS NOT NULL THEN 'available' ELSE 'unavailable' END,
     CASE WHEN state.sound AND j.pre IS NOT NULL AND j.post IS NOT NULL
          THEN passport.exact_pp(100 * (j.post - j.pre), j.high - j.low) END,
     coalesce(state.run_reason,j.post_reason,j.pre_reason)),
    (4,'threshold_attainment',
     CASE WHEN NOT state.sound OR j.target_reason IS NOT NULL OR j.post IS NULL THEN 'unavailable'
          WHEN 100 * (j.post - j.low) >= j.target * (j.high - j.low) THEN 'attained'
          ELSE 'not_attained' END,
     NULL,
     coalesce(state.run_reason,j.post_reason,j.target_reason)),
    (5,'evidence_sufficiency',
     CASE WHEN NOT state.sound THEN 'insufficient'
          WHEN j.post IS NOT NULL AND j.target_reason IS NULL THEN 'sufficient'
          WHEN j.post IS NOT NULL OR j.pre IS NOT NULL THEN 'partial'
          ELSE 'insufficient' END,
     NULL,
     coalesce(state.run_reason,j.post_reason,j.target_reason))
   ) d(position,dimension,status,value,reason_code)
), compared AS (
 SELECT c.batch_id, c.skill_id, c.position, bool_or(c.previous <> c.result) AS changed
   FROM (SELECT v.*, lag(v.result) OVER (PARTITION BY v.batch_id,v.skill_id,v.position
                                         ORDER BY v.finished_at,v.id) AS previous
           FROM (SELECT e.*, jsonb_build_array(e.status,e.value,e.reason_code) AS result
                   FROM measured e WHERE e.usable) v) c
  GROUP BY c.batch_id, c.skill_id, c.position
), bearing AS (
 SELECT batch.id, skill.namespace, skill.code, tool.namespace AS tool_namespace, tool.code AS tool_code,
        batch.destination->>'measurement_mode' IS NOT DISTINCT FROM 'raw_units' AS raw,
        nullif(array_remove(ARRAY[batch.destination#>>'{validation,occurrences,pre}',
          batch.destination#>>'{validation,occurrences,post}'],NULL),'{}') AS occurrences
   FROM "import".import_batch batch
   LEFT JOIN defs.skill_version skill ON skill.tenant_id = batch.tenant_id
        AND skill.program_id = batch.program_id AND skill.kind = 'skills'
        AND skill.id::text = batch.destination#>>'{versions,skills,id}'
   LEFT JOIN defs.skill_version tool ON tool.tenant_id = batch.tenant_id
        AND tool.program_id = batch.program_id AND tool.kind = 'instruments'
        AND tool.id::text = batch.destination#>>'{versions,instruments,id}'
  WHERE batch.tenant_id = owner_tenant AND batch.program_id = owner_program AND batch.state = 'committed'
    -- Only a known roster without this trainee proves that the batch is about other people.
    AND NOT EXISTS (
     SELECT 1 FROM core.roster_version roster
      WHERE roster.tenant_id = owner_tenant AND roster.program_id = owner_program
        AND roster.id::text = batch.destination#>>'{scope,roster_version_id}'
        AND NOT EXISTS (SELECT 1 FROM core.roster_membership member
         WHERE (member.tenant_id,member.program_id,member.roster_id)
             = (roster.tenant_id,roster.program_id,roster.id) AND member.trainee_id = subject))
), chosen AS (
 SELECT DISTINCT ON (e.skill_id,e.position) e.*, coalesce(c.changed,false) AS changed,
        -- An unknown skill, instrument or occurrence makes the comparison null, which is no proof.
        EXISTS (SELECT 1 FROM bearing b LEFT JOIN bearing own ON own.id = e.batch_id
                 WHERE b.id <> e.batch_id AND (
                  (b.raw OR (b.namespace,b.code) <> (e.namespace,e.code))
                  AND (b.tool_namespace,b.tool_code) <> (own.tool_namespace,own.tool_code)
                  AND NOT b.occurrences && own.occurrences) IS NOT TRUE) AS contested
   FROM measured e
   LEFT JOIN compared c ON (c.batch_id,c.skill_id,c.position) = (e.batch_id,e.skill_id,e.position)
  WHERE e.is_last
  -- Several batches for one skill version are always contested, so this order releases nothing.
  ORDER BY e.skill_id,e.position,e.finished_at DESC,e.id DESC
)
SELECT c.skill_id, c.position, c.dimension,
       CASE WHEN NOT held THEN c.status WHEN c.position = 5 THEN 'insufficient' ELSE 'unavailable' END,
       CASE WHEN NOT held THEN c.value END,
       CASE WHEN held THEN 'stale' ELSE c.reason_code END,
       CASE WHEN NOT c.contested THEN c.id END,
       held OR c.changed
  FROM chosen c CROSS JOIN LATERAL (SELECT c.stale OR c.contested AS held) release
UNION ALL
SELECT c.skill_id, f.position, f.dimension, f.status,
       NULL, f.reason_code, NULL, false
  FROM chosen c CROSS JOIN (VALUES
   (1,'attendance','unassessed','NO_APPROVED_SOURCE'),
   (2,'completion','unassessed','NO_APPROVED_SOURCE'),
   (6,'reviewed_practical_competency','unassessed',NULL),
   (7,'institutional_certification','external_not_recorded',NULL)) f(position,dimension,status,reason_code)
 WHERE c.position = 3
$$;
REVOKE ALL ON FUNCTION passport.passport_dimension_v(uuid,uuid,uuid) FROM PUBLIC;

-- API-PP-01, R20 read in own scope: W04-04 section 4 gives a Trainee R:O, and section 4.2 the
-- projection P-OWN (the full permitted record in their own program), and W04-03 step P9 applies M11 suppression
-- to aggregate outputs. This answer holds one person's record and no aggregate.
-- The trainee and program come only from the account binding. Own scope is identity with that
-- trainee (W04-04 E6), so a cohort or group role inside the bound program is enough.
-- The contract audits non-owner views, so a permitted own read adds no event.
CREATE FUNCTION app.m10_own_passport(proof text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; own core.trainee_account; refusal text; answer jsonb; complete boolean := false;
BEGIN
 IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'passport unavailable' USING ERRCODE='42501'; END IF;
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
 IF actor.active_role <> 'Trainee' THEN refusal := 'no_rule';
 ELSE
  SELECT * INTO own FROM core.trainee_account a
   WHERE a.tenant_id = actor.tenant_id AND a.user_id = actor.user_id;
  -- Own scope is identity with the bound trainee, so any current Trainee assignment of this
  -- session in the program is enough. The actor row describes only one of the assignments that
  -- the session holds, so its cohort and group must not decide.
  IF NOT FOUND OR NOT EXISTS (
     SELECT 1 FROM core.session_role_binding b JOIN gov.role_assignment r
       ON (r.tenant_id,r.id,r.user_id) = (b.tenant_id,b.role_assignment_id,b.user_id)
      WHERE (b.tenant_id,b.session_id) = (actor.tenant_id,actor.session_id)
        AND r.role = 'Trainee' AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
        AND (r.program_id IS NULL OR r.program_id = own.program_id)) THEN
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

 -- A batch committed after this list was made could hide a possible correction, so the statement
 -- that derives the record also proves that the list was complete. Otherwise the list is rebuilt.
 FOR attempt IN 1..5 LOOP
 DELETE FROM measure.aggregate_read_context c
  WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
 -- The key column takes the batch: this context admits whole batches and their rosters.
 INSERT INTO measure.aggregate_read_context
 SELECT pg_backend_pid(),txid_current(),b.tenant_id,b.program_id,
        CASE WHEN pg_input_is_valid(b.destination#>>'{scope,roster_version_id}','uuid')
             THEN (b.destination#>>'{scope,roster_version_id}')::uuid ELSE b.id END,b.id,b.id
   FROM "import".import_batch b
  WHERE b.tenant_id = own.tenant_id AND b.program_id = own.program_id AND b.state = 'committed';
 -- Wait for a concurrent stale marker here, so that the next statement sees it.
 PERFORM 1 FROM measure.calculation_run r
  WHERE r.tenant_id = own.tenant_id AND r.program_id = own.program_id AND r.roster_version_id IN (
   SELECT m.roster_id FROM core.roster_membership m
    WHERE m.tenant_id = own.tenant_id AND m.program_id = own.program_id
      AND m.trainee_id = own.trainee_in_program_id)
  ORDER BY r.id FOR SHARE;
 SELECT jsonb_build_object('trainee_pseudo_id',t.pseudo_id,
   'program',jsonb_strip_nulls(jsonb_build_object('id',p.id,'title_ar',p.title_ar,'title_en',p.title_en)),
   'skills',coalesce((
    SELECT jsonb_agg(jsonb_build_object('skill_version_id',s.id,
      'skill_label',jsonb_strip_nulls(jsonb_build_object('ar',s.content->>'title_ar','en',s.content->>'title_en')),
      'dimensions',v.dimensions) ORDER BY s.namespace COLLATE "C",s.code COLLATE "C",s.def_version COLLATE "C",s.id)
    FROM (SELECT d.skill_version_id, jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
            'dimension',d.dimension,'status',d.status,'value',d.value,'source_ref',d.source_run_id,
            'needs_re_review',d.needs_re_review,'reason_code',d.reason_code)) ORDER BY d.ordinal) AS dimensions
            FROM passport.passport_dimension_v(own.tenant_id,own.program_id,own.trainee_in_program_id) d
           GROUP BY d.skill_version_id) v
    JOIN defs.skill_version s ON s.tenant_id = own.tenant_id AND s.id = v.skill_version_id),'[]'::jsonb)),
   NOT EXISTS (SELECT 1 FROM "import".import_batch b
    WHERE b.tenant_id = own.tenant_id AND b.program_id = own.program_id AND b.state = 'committed'
      AND NOT EXISTS (SELECT 1 FROM measure.aggregate_read_context c WHERE c.batch_id = b.id
        AND c.backend = pg_backend_pid() AND c.transaction_id = txid_current()))
  INTO answer, complete
  FROM core.trainee_in_program t JOIN core.program p ON (p.tenant_id,p.id) = (t.tenant_id,t.program_id)
  WHERE t.tenant_id = own.tenant_id AND t.program_id = own.program_id AND t.id = own.trainee_in_program_id;
 EXIT WHEN complete;
 END LOOP;
 DELETE FROM measure.aggregate_read_context c
  WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current();
 IF answer IS NULL OR complete IS NOT TRUE THEN RAISE EXCEPTION 'passport unavailable'; END IF;
 RETURN answer;
END $$;
REVOKE ALL ON FUNCTION app.m10_own_passport(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m10_own_passport(text) TO qisha_app;

RESET ROLE;
