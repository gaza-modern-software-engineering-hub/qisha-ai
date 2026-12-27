-- Controlled disposable profile: C-01 to C-07 and C-10 to C-13 for the qisha_app login.
-- Requires 030, 041 to 044, 046 and 056. The application gets no table access. Each function binds
-- its step to the session proof, derives every fact from storage and returns a refusal instead
-- of raising it, so that the caller can commit one denial.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- The reason catalogue of C-06 and C-10 (M15): the decision or loop event that each approved
-- code may explain. Global reference data: no tenant, no application access. It is sealed after
-- this approval, so another code needs its own approval and migration.
CREATE TABLE decision.review_reason_code (
    operation text NOT NULL,
    action text NOT NULL,
    code text NOT NULL CHECK (code ~ '^[A-Za-z][A-Za-z0-9_-]{0,63}$'),
    note_required boolean NOT NULL DEFAULT false,
    catalogue_id text NOT NULL CHECK (length(btrim(catalogue_id)) > 0),
    catalogue_version text NOT NULL CHECK (length(btrim(catalogue_version)) > 0),
    approval_ref text NOT NULL CHECK (length(btrim(approval_ref)) > 0),
    PRIMARY KEY (operation, action, code),
    CHECK (operation = 'API-C-06' AND action IN ('accept', 'modify', 'reject')
           OR operation = 'API-C-10' AND action IN ('close', 'reopen'))
);
INSERT INTO decision.review_reason_code
SELECT approved.operation, approved.action, approved.code, approved.code = 'LOOP-NO-ACTION-NEEDED',
       'm15.decision_loop_reason', '1.0.0', 'PR55-reason-codes-approval'
FROM (VALUES
    ('API-C-06', 'accept', 'REV-EVIDENCE-SUPPORTS'),
    ('API-C-06', 'modify', 'REV-SCOPE-NARROWED'),
    ('API-C-06', 'modify', 'REV-WORDING-CLARIFIED'),
    ('API-C-06', 'modify', 'REV-FEEDBACK-CONTRADICTS'),
    ('API-C-06', 'reject', 'REV-FEEDBACK-CONTRADICTS'),
    ('API-C-06', 'reject', 'REV-EVIDENCE-INSUFFICIENT'),
    ('API-C-06', 'reject', 'REV-NOT-APPLICABLE'),
    ('API-C-06', 'reject', 'REV-ALREADY-ADDRESSED'),
    ('API-C-10', 'close', 'LOOP-FOLLOWUP-RECORDED'),
    ('API-C-10', 'close', 'LOOP-DRAFT-REJECTED'),
    ('API-C-10', 'close', 'LOOP-NO-ACTION-NEEDED'),
    ('API-C-10', 'reopen', 'LOOP-DECISION-RECONSIDERED'),
    ('API-C-10', 'reopen', 'LOOP-ESCALATED-REVIEW')
) approved(operation, action, code);
ALTER TABLE decision.review_reason_code ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.review_reason_code FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_read ON decision.review_reason_code FOR SELECT TO qisha_f05_03_owner USING (true);
CREATE TRIGGER immutable_catalogue BEFORE INSERT OR UPDATE OR DELETE OR TRUNCATE ON decision.review_reason_code
    FOR EACH STATEMENT EXECUTE FUNCTION decision.reject_recommendation_history_change();
REVOKE ALL ON TABLE decision.review_reason_code FROM PUBLIC, qisha_app;

-- Whether an M11 release that still replays, as a report requires, covers every cell and
-- statistic that decides a rule on this metric. The
-- existence and state of a draft follow from them, so an unreleased one is unknown to callers.
CREATE FUNCTION m11_private.metric_released(t uuid, p_run uuid, p_metric text) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT EXISTS (
        SELECT 1 FROM m11_private.release_run r
        JOIN m11_private.release_history h ON h.tenant_id = r.tenant_id AND h.state = 'complete'
        JOIN (VALUES ('improvement_pp', ARRAY['E', 'K'], 'delta'), ('improvement_raw', ARRAY['E', 'K'], 'delta'),
                     ('pair_coverage_pct', ARRAY['E', 'K'], NULL), ('evidence_coverage_pct', ARRAY['E', 'V'], NULL),
                     ('attainment_pct', ARRAY['E', 'V', 'A'], NULL), ('mean_gap_pp', ARRAY['E', 'V', 'A'], 'gap')
             ) need(metric, cells, statistic) ON need.metric = p_metric
        WHERE (r.tenant_id, r.run_id) = (t, p_run) AND m11_private.release_replays(r.tenant_id, r.release_id)
          AND need.cells <@ ARRAY(
              SELECT l.cell_name::text FROM gov.released_cell_ledger l
              WHERE (l.tenant_id, l.release_id, l.state) = (r.tenant_id, r.release_id, 'released'))
          AND (need.statistic IS NULL OR EXISTS (
              SELECT 1 FROM m11_private.release_contribution c
              WHERE (c.tenant_id, c.release_id, c.kind) = (r.tenant_id, r.release_id, need.statistic))))
$$;

CREATE FUNCTION decision.refused(p_status integer, p_code text, p_reason text DEFAULT NULL) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('refused', jsonb_build_object('status', p_status, 'code', p_code, 'reason', p_reason))
$$;

CREATE FUNCTION decision.loop_audit(
    t uuid, p_actor uuid, p_role text, p_type text, p_resource text, p_id text, p_action text, p_at timestamptz,
    p_reference text, p_reason text DEFAULT NULL, p_coi text DEFAULT NULL, p_justification uuid DEFAULT NULL,
    p_versions text[] DEFAULT '{}', p_before text DEFAULT NULL
) RETURNS text LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type, resource_id, action, outcome,
        reason_code, policy_version, reference, before_reference, coi_result, justification_ref, versions)
    VALUES (t, gen_random_uuid()::text, p_at, p_type, p_actor::text, p_role, p_resource, p_id, p_action,
            'succeeded', p_reason, 'qisha-access-matrix-1.0.0', p_reference, p_before, p_coi, p_justification,
            p_versions)
    RETURNING id
$$;

-- The level of the caller's own current duty over one group: 'cohort', 'group' or NULL.
-- A cohort duty counts only with a session role that covers the group, as in C-06.
CREATE FUNCTION decision.staff_level(
    proof text, p_program uuid, p_cohort uuid, p_group uuid, p_duty text, p_level text DEFAULT NULL
) RETURNS text LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record; held record; initial_role text;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    initial_role := actor.active_role;
    SELECT s.id, CASE WHEN s.group_id IS NULL THEN 'cohort' ELSE 'group' END AS level INTO held
    FROM core.staff_assignment s
    WHERE (s.tenant_id, s.user_id, s.program_id, s.cohort_id, s.duty)
        = (actor.tenant_id, actor.user_id, p_program, p_cohort, p_duty)
      AND (s.group_id IS NULL AND p_level IS DISTINCT FROM 'group'
           OR s.group_id = p_group AND p_level IS DISTINCT FROM 'cohort')
      AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
    ORDER BY s.group_id NULLS FIRST, s.id LIMIT 1 FOR SHARE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    -- Check again after a lock that may have waited.
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND OR actor.active_role IS DISTINCT FROM initial_role OR NOT EXISTS (
        SELECT 1 FROM int001_private.session_scope(
            actor.tenant_id, actor.session_id, p_program, p_cohort, p_group)
    ) OR NOT EXISTS (
        SELECT 1 FROM core.staff_assignment s WHERE (s.tenant_id, s.id) = (actor.tenant_id, held.id)
          AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
    ) THEN
        RETURN NULL;
    END IF;
    RETURN held.level;
END $$;

-- Whether an account may act as a reviewer of this cohort's group now. An expert needs the
-- role; a manager or an M&E officer needs the exact governed delegation as well.
CREATE FUNCTION decision.reviewer_role(
    t uuid, p_account uuid, p_program uuid, p_cohort uuid, p_group uuid, p_role text DEFAULT NULL
) RETURNS text LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT r.role FROM gov.role_assignment r
    JOIN core.user_account u ON (u.tenant_id, u.id) = (r.tenant_id, r.user_id) AND u.active
    WHERE (r.tenant_id, r.user_id) = (t, p_account) AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
      AND (r.program_id IS NULL OR r.program_id = p_program) AND (r.cohort_id IS NULL OR r.cohort_id = p_cohort)
      AND (r.group_id IS NULL OR r.group_id = p_group) AND (p_role IS NULL OR r.role = p_role)
      AND (r.role = 'ExpertApprover' OR r.role IN ('TrainingManager', 'MEOfficer') AND EXISTS (
          SELECT 1 FROM gov.scoped_grant g
          JOIN audit.governance_authority_event e ON (e.tenant_id, e.authority_id, e.id, e.actor_id, e.event_type)
            = (g.tenant_id, g.id, g.audit_ref, g.approved_by, 'grant.approved')
          WHERE (g.tenant_id, g.subject_user_id, g.grantee_role, g.grant_type, g.purpose_code, g.program_id, g.cohort_id)
              = (t, p_account, r.role, 'delegated_review', 'REVIEW_DECISION', p_program, p_cohort)
            AND g.group_id IS NULL AND g.revoked_at IS NULL AND g.validity @> clock_timestamp()))
      AND EXISTS (
          SELECT 1 FROM core.staff_assignment s
          WHERE (s.tenant_id, s.user_id, s.program_id, s.cohort_id, s.duty)
              = (t, p_account, p_program, p_cohort, 'reviewer')
            AND s.group_id IS NULL AND s.revoked_at IS NULL AND s.validity @> clock_timestamp())
    ORDER BY (r.role = 'ExpertApprover') DESC, r.id LIMIT 1
$$;

-- The drafter, the requester and the cohort trainers of the evidence period and of today,
-- as in m09/identity.py. NULL means that a party is unknown.
CREATE FUNCTION decision.review_parties(t uuid, p_recommendation text) RETURNS uuid[]
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT ARRAY[rule.drafter_id, made.requested_by] || ARRAY(
        SELECT DISTINCT s.user_id FROM core.staff_assignment s
        WHERE (s.tenant_id, s.program_id, s.cohort_id, s.duty) = (t, r.program_id, r.cohort_id, 'trainer')
          AND ((s.validity && span.period
                AND (s.revoked_at IS NULL OR s.revoked_at > greatest(lower(s.validity), lower(span.period))))
               OR (s.validity @> clock_timestamp() AND s.revoked_at IS NULL)))
    FROM decision.recommendation r
    JOIN decision.recommendation_rule_version rule ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
    JOIN decision.recommendation_generation made ON (made.tenant_id, made.recommendation_id) = (r.tenant_id, r.id)
    JOIN core.cohort c ON (c.tenant_id, c.program_id, c.id) = (r.tenant_id, r.program_id, r.cohort_id)
    CROSS JOIN LATERAL (SELECT tstzrange(lower(c.period)::timestamp AT TIME ZONE 'UTC',
                                         upper(c.period)::timestamp AT TIME ZONE 'UTC') AS period) span
    WHERE (r.tenant_id, r.id) = (t, p_recommendation) AND isfinite(lower(c.period)) AND isfinite(upper(c.period))
$$;

-- 'clear', 'conflict' or 'unknown'. People are compared, not accounts, over their whole
-- verified history. The caller holds M01's fence, so that no binding changes meanwhile.
CREATE FUNCTION decision.independence(t uuid, p_account uuid, p_parties uuid[]) RETURNS text
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT CASE
        WHEN p_parties IS NULL OR array_position(p_parties, NULL) IS NOT NULL
          OR coalesce((SELECT e.operation FROM int001_private.identity_staff_binding_event e
                       WHERE (e.tenant_id, e.account_id) = (t, p_account)
                       ORDER BY e.revision DESC LIMIT 1), 'revoke') = 'revoke'
          OR EXISTS (SELECT 1 FROM unnest(p_parties) party(id) WHERE NOT EXISTS (
                SELECT 1 FROM int001_private.identity_staff_binding_event e
                WHERE (e.tenant_id, e.account_id) = (t, party.id))) THEN 'unknown'
        WHEN EXISTS (
            SELECT 1 FROM int001_private.identity_staff_persons(t, p_account) own
            JOIN (SELECT person.person_id FROM unnest(p_parties) party(id)
                  CROSS JOIN LATERAL int001_private.identity_staff_persons(t, party.id) person) other
              ON other.person_id = own.person_id) THEN 'conflict'
        ELSE 'clear' END
$$;

CREATE FUNCTION decision.eligible_reviewers(
    t uuid, p_program uuid, p_cohort uuid, p_group uuid, p_parties uuid[]
) RETURNS uuid[] LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT ARRAY(
        SELECT DISTINCT s.user_id FROM core.staff_assignment s
        WHERE (s.tenant_id, s.program_id, s.cohort_id, s.duty) = (t, p_program, p_cohort, 'reviewer')
          AND s.group_id IS NULL
          AND decision.reviewer_role(t, s.user_id, p_program, p_cohort, p_group) IS NOT NULL
          AND decision.independence(t, s.user_id, p_parties) = 'clear')
$$;

-- First step of every write: session, CSRF, role, step-up, then the caller's duty over the
-- exact group. It locks the recommendation and then the run, as C-06 and C-11 do, and M01's
-- fence. An unknown, foreign, out-of-scope or unreleased resource gives the same not_found.
CREATE FUNCTION decision.open_loop(proof text, csrf text, op text, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record; rec decision.recommendation; run measure.calculation_run; rule_metric text; head_cycle integer;
        head_review uuid;
        rec_id text := replace(p_id::text, '-', ''); level text; reviewing boolean := op IN ('API-C-06', 'API-C-10');
        link uuid; revision bigint; status text; reviewer uuid; stale boolean;
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Decision loop unavailable' USING ERRCODE = '42501';
    ELSIF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'The decision loop requires read committed isolation' USING ERRCODE = '25000';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN decision.refused(401, 'unauthenticated');
    ELSIF app.int001_csrf_valid(proof, csrf) IS DISTINCT FROM true THEN
        RETURN decision.refused(403, 'csrf_rejected');
    ELSIF NOT coalesce(CASE
            WHEN op IN ('API-C-01', 'API-C-04') THEN actor.active_role = 'MEOfficer'
            WHEN op IN ('API-C-05', 'API-C-07', 'API-C-11') THEN actor.active_role = 'TrainingManager'
            WHEN reviewing THEN actor.active_role IN ('ExpertApprover', 'TrainingManager', 'MEOfficer') END, false) THEN
        RETURN decision.refused(403, 'forbidden');
    ELSIF reviewing AND actor.fresh_step_up IS NOT TRUE THEN
        RETURN decision.refused(403, 'reauth_required');
    ELSIF p_id IS NULL THEN
        RETURN decision.refused(404, 'not_found');
    END IF;
    IF op = 'API-C-01' THEN
        SELECT * INTO run FROM measure.calculation_run r WHERE (r.tenant_id, r.id) = (actor.tenant_id, p_id);
    ELSE
        IF op = 'API-C-11' THEN
            SELECT p.recommendation_id INTO rec_id FROM decision.review_publication p
            WHERE (p.tenant_id, p.review_id) = (actor.tenant_id, p_id);
        END IF;
        SELECT * INTO rec FROM decision.recommendation r
        WHERE (r.tenant_id, r.id) = (actor.tenant_id, rec_id) AND r.state IN ('draft', 'pending_review');
        SELECT * INTO run FROM measure.calculation_run r WHERE (r.tenant_id, r.id) = (actor.tenant_id, rec.run_id);
    END IF;
    IF run.id IS NULL THEN
        RETURN decision.refused(404, 'not_found');
    END IF;
    level := decision.staff_level(proof, run.program_id, run.cohort_id, run.group_id,
        CASE WHEN reviewing THEN 'reviewer' WHEN actor.active_role = 'MEOfficer' THEN 'me' ELSE 'manager' END,
        CASE op WHEN 'API-C-01' THEN 'group' WHEN 'API-C-11' THEN NULL ELSE 'cohort' END);
    IF level IS NULL THEN
        RETURN decision.refused(404, 'not_found');
    END IF;
    IF op <> 'API-C-01' THEN
        PERFORM 1 FROM decision.recommendation r WHERE (r.tenant_id, r.id) = (rec.tenant_id, rec.id) FOR UPDATE;
    END IF;
    PERFORM 1 FROM measure.calculation_run r WHERE (r.tenant_id, r.id) = (run.tenant_id, run.id) FOR UPDATE;
    PERFORM 1 FROM int001_private.authority_fence f WHERE f.tenant_id = actor.tenant_id FOR SHARE;
    -- Check again after locks that may have waited.
    IF decision.staff_level(proof, run.program_id, run.cohort_id, run.group_id,
            CASE WHEN reviewing THEN 'reviewer' WHEN actor.active_role = 'MEOfficer' THEN 'me' ELSE 'manager' END,
            level) IS NULL THEN
        RETURN decision.refused(404, 'not_found');
    END IF;
    stale := EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id, e.run_id) = (run.tenant_id, run.id));
    IF op <> 'API-C-01' THEN
        SELECT r.content->>'metric' INTO rule_metric FROM decision.recommendation_rule_version r
        WHERE (r.tenant_id, r.id) = (rec.tenant_id, rec.rule_id);
        IF NOT m11_private.metric_released(run.tenant_id, run.id, rule_metric) THEN
            RETURN decision.refused(404, 'not_found');
        END IF;
        SELECT e.id INTO link FROM decision.recommendation_evidence e
        WHERE (e.tenant_id, e.recommendation_id) = (rec.tenant_id, rec.id);
        SELECT c.cycle, h.id INTO head_cycle, head_review FROM decision.review_cycle c
        LEFT JOIN decision.review h ON (h.tenant_id, h.recommendation_id, h.review_cycle)
                                     = (c.tenant_id, c.recommendation_id, c.cycle)
        WHERE (c.tenant_id, c.recommendation_id) = (rec.tenant_id, rec.id) ORDER BY c.cycle DESC LIMIT 1;
        SELECT c.revision, c.status, c.reviewer_id INTO revision, status, reviewer
        FROM decision.review_coordination_command c
        WHERE (c.tenant_id, c.recommendation_id, c.cycle) = (rec.tenant_id, rec.id, coalesce(head_cycle, 1))
        ORDER BY c.revision DESC LIMIT 1;
        IF reviewing AND decision.reviewer_role(
                run.tenant_id, actor.user_id, run.program_id, run.cohort_id, run.group_id, actor.active_role) IS NULL
           OR op = 'API-C-06' AND reviewer IS DISTINCT FROM actor.user_id THEN
            RETURN decision.refused(404, 'not_found');
        END IF;
    END IF;
    RETURN jsonb_build_object(
        'tenant_id', run.tenant_id, 'user_id', actor.user_id, 'role', actor.active_role,
        'program_id', run.program_id, 'cohort_id', run.cohort_id, 'group_id', run.group_id, 'level', level,
        'run_id', run.id, 'roster_version_id', run.roster_version_id, 'manifest', run.input_manifest_sha256,
        'stale', stale, 'recommendation_id', rec.id, 'draft_sha256', rec.draft_sha256,
        'base_version', rec.version, 'version', rec.version + (link IS NOT NULL)::integer, 'link', link,
        'cycle', coalesce(head_cycle, 1), 'opened', head_cycle IS NOT NULL, 'review_id', head_review,
        'revision', coalesce(revision, 0), 'status', coalesce(status, rec.state), 'reviewer', reviewer,
        'parties', CASE WHEN op NOT IN ('API-C-01', 'API-C-04')
                                          THEN to_jsonb(decision.review_parties(rec.tenant_id, rec.id)) END);
END $$;

-- The exact scope of a write, for the canonical M02 policy. It leaves nothing behind.
CREATE FUNCTION app.m09_open_loop(proof text, csrf text, op text, p_id uuid) RETURNS jsonb
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT CASE WHEN opened ? 'refused' THEN opened ELSE (
        SELECT jsonb_object_agg(key, value) FROM jsonb_each(opened)
        WHERE key IN ('tenant_id', 'program_id', 'cohort_id', 'group_id', 'level', 'run_id', 'roster_version_id',
                      'recommendation_id', 'status', 'parties', 'stale')) END
    FROM decision.open_loop(proof, csrf, op, p_id) opened
$$;

CREATE FUNCTION decision.parties(opened jsonb) RETURNS uuid[]
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN jsonb_typeof(opened->'parties') = 'array'
        THEN ARRAY(SELECT value::uuid FROM jsonb_array_elements_text(opened->'parties')) END
$$;

-- An exact stored value as numerator and denominator, and as the text that evidence holds.
CREATE FUNCTION decision.exact_value(node jsonb) RETURNS numeric[]
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT CASE jsonb_typeof(node)
        WHEN 'number' THEN ARRAY[(node#>>'{}')::numeric, 1]
        WHEN 'array' THEN CASE WHEN node->>0 = 'fraction' THEN ARRAY[(node->>1)::numeric, (node->>2)::numeric] END
        WHEN 'string' THEN ARRAY[split_part(node#>>'{}', '/', 1)::numeric,
                                 coalesce(nullif(split_part(node#>>'{}', '/', 2), ''), '1')::numeric] END
$$;
CREATE FUNCTION decision.exact_text(value numeric[]) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT value[1]::text || CASE WHEN value[2] = 1 THEN '' ELSE '/' || value[2]::text END
$$;

-- C-01: the deterministic drafts and coded abstentions of the approved rules for one current
-- run. Everything is read from storage, so a caller can choose only the run and the rules.
-- The answer is the same for a draft and an abstention, because the difference is a result.
CREATE FUNCTION app.m08_generate(proof text, csrf text, key uuid, p_run uuid, p_rules uuid[]) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; opened jsonb; request jsonb; receipt record; response jsonb; source record; r record;
        exclusions text[]; reason text; metric text; observed numeric[]; coverage numeric[]; bound numeric[];
        population integer; evidence jsonb; digest text; happened timestamptz; event_id text; period text; e integer;
        k integer; v integer; state text;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    PERFORM pg_advisory_xact_lock(hashtextextended(
        format('%s:%s:API-C-01:%s', actor.tenant_id, actor.user_id, key), 43));
    opened := decision.open_loop(proof, csrf, 'API-C-01', p_run);
    IF opened ? 'refused' THEN
        RETURN opened;
    ELSIF key IS NULL OR coalesce(cardinality(p_rules), 0) NOT BETWEEN 1 AND 100 THEN
        RETURN decision.refused(422, 'validation_failed');
    END IF;
    request := jsonb_build_object('run_id', p_run, 'rule_version_ids',
        (SELECT jsonb_agg(DISTINCT id ORDER BY id) FROM unnest(p_rules) id));
    SELECT c.request, c.response INTO receipt FROM decision.recommendation_command c
    WHERE (c.tenant_id, c.actor_id, c.operation, c.idempotency_key)
        = (actor.tenant_id, actor.user_id, 'generate', key::text);
    IF FOUND THEN
        RETURN CASE WHEN receipt.request = request THEN jsonb_build_object('body', receipt.response, 'replayed', true)
               ELSE decision.refused(409, 'idempotency_key_reused') END;
    ELSIF (opened->>'stale')::boolean THEN
        RETURN decision.refused(409, 'state_conflict');
    ELSIF EXISTS (SELECT 1 FROM unnest(p_rules) wanted(id) WHERE NOT EXISTS (
            SELECT 1 FROM decision.recommendation_rule_version rule
            WHERE (rule.tenant_id, rule.id, rule.state) = (actor.tenant_id, wanted.id, 'approved')
              AND decision.reference_wording(rule.content))) THEN
        RETURN decision.refused(422, 'validation_failed');
    END IF;
    SELECT * INTO source FROM measure.follow_up_evidence(actor.tenant_id, p_run);
    IF NOT FOUND THEN
        RETURN decision.refused(409, 'state_conflict');
    END IF;
    SELECT lower(c.period)::text || '/' || upper(c.period)::text INTO period FROM core.cohort c
    WHERE (c.tenant_id, c.id) = (actor.tenant_id, (opened->>'cohort_id')::uuid);
    exclusions := ARRAY(SELECT entry->>0
        FROM jsonb_array_elements(measure.manifest_field(source.result, 'exclusions')->1) entry);
    state := measure.manifest_field(source.result, 'status')#>>'{}';
    e := (measure.manifest_field(source.result, 'E')#>>'{}')::integer;
    k := (measure.manifest_field(source.result, 'K')#>>'{}')::integer;
    v := (measure.manifest_field(source.result, 'V')#>>'{}')::integer;
    happened := clock_timestamp();
    FOR r IN SELECT rule.* FROM decision.recommendation_rule_version rule
             WHERE rule.tenant_id = actor.tenant_id AND rule.id = ANY(p_rules) ORDER BY rule.id LOOP
        metric := r.content->>'metric';
        observed := decision.exact_value(measure.manifest_field(source.result, metric));
        coverage := decision.exact_value(measure.manifest_field(source.result,
            CASE WHEN metric IN ('improvement_pp', 'improvement_raw', 'pair_coverage_pct')
                 THEN 'pair_coverage_pct' ELSE 'evidence_coverage_pct' END));
        population := CASE WHEN metric IN ('improvement_pp', 'improvement_raw') THEN k
                           WHEN metric IN ('attainment_pct', 'mean_gap_pp') THEN v ELSE e END;
        bound := decision.exact_value(r.content->'coverage_threshold');
        -- The order of the reasons is that of the reference engine in m08/recommendations.py.
        reason := CASE
            WHEN exclusions && ARRAY['EX-CONFLICT-QUARANTINE', 'EX-ATTEMPT-TIE-SUSPENDED'] THEN 'conflicting_evidence'
            WHEN exclusions && ARRAY['EX-PRE-INCOMPATIBLE', 'EX-POST-VERSION-MISMATCH'] THEN 'non_equivalent_instrument'
            WHEN state = 'NO_APPROVED_TARGET' AND metric IN ('attainment_pct', 'mean_gap_pp', 'evidence_coverage_pct')
                THEN 'no_approved_target'
            WHEN (state = 'RAW_UNITS_ONLY') <> (metric = 'improvement_raw')
                 AND NOT (state = 'RAW_UNITS_ONLY' AND metric = 'pair_coverage_pct') THEN 'evidence_unavailable'
            WHEN state NOT IN ('OK', 'NO_APPROVED_TARGET', 'RAW_UNITS_ONLY') OR coalesce(population, 0) <= 0
                 OR coverage IS NULL OR period IS NULL
                 OR source.definitions->'instruments'->>'id' IS NULL THEN 'evidence_incomplete'
            WHEN coverage[1] * bound[2] < bound[1] * coverage[2] THEN 'insufficient_coverage'
            WHEN observed IS NULL THEN 'evidence_unavailable' END;
        IF reason IS NULL THEN
            bound := decision.exact_value(r.content->'threshold');
            reason := CASE
                WHEN NOT CASE r.content->>'operator'
                    WHEN 'lt' THEN observed[1] * bound[2] < bound[1] * observed[2]
                    WHEN 'lte' THEN observed[1] * bound[2] <= bound[1] * observed[2]
                    WHEN 'gt' THEN observed[1] * bound[2] > bound[1] * observed[2]
                    ELSE observed[1] * bound[2] >= bound[1] * observed[2] END THEN 'no_match'
                WHEN r.content->'exceptions' ? ('exclude_cohort:' || (opened->>'cohort_id')) THEN 'exception_applies'
                WHEN r.content->>'output_type' = 'abstain' THEN 'rule_abstain'
                WHEN r.content->>'output_type' = 'evidence_request' THEN 'evidence_requested' END;
        END IF;
        evidence := jsonb_build_object(
            'run_id', p_run, 'manifest_sha256', opened->>'manifest', 'rule_version_id', r.id,
            'rule_version', r.version, 'rule_content_sha256', r.content_sha256, 'claim_type', 'descriptive');
        IF reason IS NOT NULL THEN
            digest := encode(sha256(convert_to(concat_ws(':', 'abstention', 'v1', actor.tenant_id,
                opened->>'program_id', opened->>'cohort_id', p_run, r.id, opened->>'manifest', r.content_sha256,
                reason), 'UTF8')), 'hex');
            INSERT INTO decision.recommendation (tenant_id, id, program_id, cohort_id, rule_id, run_id, draft_sha256,
                                                 evidence, state, reason_code)
            SELECT actor.tenant_id, left(digest, 32), (opened->>'program_id')::uuid, (opened->>'cohort_id')::uuid,
                   r.id, p_run, digest, evidence, 'abstained', reason
            WHERE NOT EXISTS (SELECT 1 FROM decision.recommendation d
                              WHERE (d.tenant_id, d.id) = (actor.tenant_id, left(digest, 32)));
            IF FOUND THEN
                PERFORM decision.loop_audit(actor.tenant_id, actor.user_id, actor.active_role, 'rec.abstained', 'R16',
                    left(digest, 32), 'C', happened, p_run::text, reason);
            END IF;
            CONTINUE;
        END IF;
        evidence := evidence || jsonb_build_object(
            'metric', metric, 'observed', decision.exact_text(observed), 'threshold', r.content->>'threshold',
            'denominator', population, 'coverage_pct', decision.exact_text(coverage),
            'instrument_version', source.definitions->'instruments'->>'id', 'period', period,
            'limitations', format('Descriptive result of one group. %s of %s eligible participants are not in it.',
                                  e - CASE WHEN metric IN ('attainment_pct', 'mean_gap_pp', 'evidence_coverage_pct')
                                           THEN v ELSE k END, e),
            'template_en', r.content->>'template_en', 'template_ar', r.content->>'template_ar',
            'output_type', r.content->>'output_type');
        -- The canonical JSON of the reference engine: sorted keys and no spaces.
        digest := encode(sha256(convert_to(format('{"cohort":"%s","evidence":{%s},"program":"%s","tenant":"%s"}',
            opened->>'cohort_id',
            (SELECT string_agg(to_jsonb(field.key)::text || ':' || field.value::text, ',' ORDER BY field.key COLLATE "C")
             FROM jsonb_each(evidence) field),
            opened->>'program_id', actor.tenant_id), 'UTF8')), 'hex');
        INSERT INTO decision.recommendation (tenant_id, id, program_id, cohort_id, rule_id, run_id, draft_sha256, evidence)
        SELECT actor.tenant_id, left(digest, 32), (opened->>'program_id')::uuid, (opened->>'cohort_id')::uuid,
               r.id, p_run, digest, evidence
        WHERE NOT EXISTS (SELECT 1 FROM decision.recommendation d
                          WHERE (d.tenant_id, d.id) = (actor.tenant_id, left(digest, 32)));
        -- The first authenticated requester stays the requester of the draft.
        IF FOUND THEN
            event_id := decision.loop_audit(actor.tenant_id, actor.user_id, actor.active_role, 'rec.generated', 'R16',
                left(digest, 32), 'C', happened, p_run::text);
            INSERT INTO decision.recommendation_generation (
                tenant_id, recommendation_id, run_id, rule_id, requested_by, requested_at, audit_event_id)
            VALUES (actor.tenant_id, left(digest, 32), p_run, r.id, actor.user_id, happened, event_id);
        END IF;
    END LOOP;
    response := jsonb_build_object('job_id', gen_random_uuid(), 'state', 'succeeded',
                                   'resource_type', 'calculation_run', 'resource_id', p_run);
    INSERT INTO decision.recommendation_command (tenant_id, actor_id, operation, idempotency_key, request, response)
    VALUES (actor.tenant_id, actor.user_id, 'generate', key::text, request, response);
    RETURN jsonb_build_object('body', response, 'replayed', false);
END $$;

-- API-M-10 for a generation, for the officer who requested it. Generation completes in its own
-- request, so its receipt is the job. An unknown and a foreign job both give NULL.
CREATE FUNCTION app.m08_generation_job(proof text, p_job uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; found_job jsonb;
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Generation job unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT jsonb_build_object('program_id', r.program_id, 'cohort_id', r.cohort_id, 'group_id', r.group_id,
        'level', 'group', 'run_id', r.id, 'body', c.response || jsonb_build_object('type', 'rec.generate'))
    INTO found_job
    FROM decision.recommendation_command c
    JOIN measure.calculation_run r ON (r.tenant_id, r.id) = (c.tenant_id, (c.response->>'resource_id')::uuid)
    WHERE (c.tenant_id, c.actor_id, c.operation, actor.active_role)
        = (actor.tenant_id, actor.user_id, 'generate', 'MEOfficer')
      AND c.response->>'job_id' = p_job::text
      AND decision.staff_level(proof, r.program_id, r.cohort_id, r.group_id, 'me', 'group') IS NOT NULL;
    RETURN found_job;
END $$;

CREATE FUNCTION decision.recommendation_view(opened jsonb, p_state text, p_version bigint) RETURNS jsonb
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('id', (opened->>'recommendation_id')::uuid, 'state', p_state, 'version', p_version,
                              'claim_type', 'descriptive', 'draft_sha256', opened->>'draft_sha256')
$$;

-- C-04 without feedback evidence. A theme aggregate needs an affirmative M11 release of the
-- theme projection. No such release exists, so nothing here can store one.
CREATE FUNCTION app.m08_link_no_feedback(proof text, csrf text, p_id uuid, if_match text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE opened jsonb; made uuid := gen_random_uuid(); version bigint;
BEGIN
    opened := decision.open_loop(proof, csrf, 'API-C-04', p_id);
    IF opened ? 'refused' THEN
        RETURN opened;
    ELSIF coalesce(if_match, '') = '' THEN
        RETURN decision.refused(428, 'precondition_required');
    ELSIF if_match <> format('"%s"', opened->>'version') THEN
        RETURN decision.refused(412, 'precondition_failed');
    ELSIF (opened->>'stale')::boolean OR opened->>'link' IS NOT NULL OR (opened->>'opened')::boolean
       OR opened->>'status' <> 'draft' THEN
        RETURN decision.refused(409, 'state_conflict');
    END IF;
    version := (opened->>'base_version')::bigint;
    INSERT INTO decision.recommendation_evidence (tenant_id, recommendation_id, id, draft_version, actor_id, kind)
    VALUES ((opened->>'tenant_id')::uuid, opened->>'recommendation_id', made, version, (opened->>'user_id')::uuid,
            'no_feedback_evidence');
    PERFORM decision.loop_audit((opened->>'tenant_id')::uuid, (opened->>'user_id')::uuid, opened->>'role',
        'rec.evidence_linked', 'R16', opened->>'recommendation_id', 'C', clock_timestamp(), made::text,
        p_versions => ARRAY[version::text, (version + 1)::text], p_before => opened->>'draft_sha256');
    RETURN jsonb_build_object('etag', format('"%s"', version + 1), 'body',
        decision.recommendation_view(opened, 'draft', version + 1)
        || jsonb_build_object('evidence', jsonb_build_object('feedback_evidence', 'no_feedback_evidence')));
END $$;

-- C-05 with a reviewer, and C-07 without one. Eligibility comes from storage alone. The
-- coordinator counts as a party, so nobody can assign a review to the same person.
CREATE FUNCTION app.m09_coordinate(
    proof text, csrf text, op text, p_id uuid, key text, if_match text, p_reviewer uuid
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; opened jsonb; receipt record; parties uuid[]; eligible uuid[]; standing text;
        sequence bigint; escalation uuid; event_id text; happened timestamptz; next_status text; tag text;
        t uuid; rec text; number integer; next_revision bigint;
BEGIN
    IF op IS NULL OR op NOT IN ('API-C-05', 'API-C-07') OR (op = 'API-C-05') <> (p_reviewer IS NOT NULL) THEN
        RAISE EXCEPTION 'Coordination unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    PERFORM pg_advisory_xact_lock(hashtextextended(
        format('%s:%s:%s:%s', actor.tenant_id, actor.user_id, op, key), 40));
    opened := decision.open_loop(proof, csrf, op, p_id);
    IF opened ? 'refused' THEN
        RETURN opened;
    ELSIF (opened->>'stale')::boolean THEN
        RETURN decision.refused(404, 'not_found');
    ELSIF coalesce(if_match, '') = '' OR coalesce(key, '') = '' THEN
        RETURN decision.refused(428, 'precondition_required');
    ELSIF key !~ '^[!-~]{1,255}$' THEN
        RETURN decision.refused(422, 'validation_failed');
    END IF;
    t := (opened->>'tenant_id')::uuid; rec := opened->>'recommendation_id'; number := (opened->>'cycle')::integer;
    SELECT c.recommendation_id, c.request_version, c.reviewer_id, c.cycle, c.revision, c.status, c.escalation_id
    INTO receipt FROM decision.review_coordination_command c
    WHERE (c.tenant_id, c.actor_id, c.operation, c.idempotency_key) = (t, actor.user_id, op, key);
    IF FOUND AND (receipt.recommendation_id, receipt.request_version, receipt.reviewer_id)
             IS DISTINCT FROM (rec, if_match, p_reviewer) THEN
        RETURN decision.refused(409, 'idempotency_key_reused');
    ELSIF (CASE WHEN receipt.revision IS NOT NULL
                THEN (receipt.cycle, receipt.revision) <> (number, (opened->>'revision')::bigint)
                ELSE if_match <> format('"%s:%s:%s"', opened->>'version', number, opened->>'revision') END) THEN
        RETURN decision.refused(412, 'precondition_failed');
    ELSIF opened->>'review_id' IS NOT NULL
       OR receipt.revision IS NULL AND op = 'API-C-07' AND opened->>'status' = 'pending_reviewer' THEN
        RETURN decision.refused(409, 'state_conflict');
    END IF;
    parties := decision.parties(opened);
    standing := decision.independence(t, actor.user_id, '{}'::uuid[]);
    IF parties IS NULL OR standing = 'unknown' OR EXISTS (
            SELECT 1 FROM unnest(parties) party(id) WHERE NOT EXISTS (
                SELECT 1 FROM int001_private.identity_staff_binding_event e
                WHERE (e.tenant_id, e.account_id) = (t, party.id))) THEN
        RETURN decision.refused(503, 'unavailable', 'review_authority_unavailable');
    END IF;
    eligible := decision.eligible_reviewers(t, (opened->>'program_id')::uuid, (opened->>'cohort_id')::uuid,
                                            (opened->>'group_id')::uuid, parties || actor.user_id);
    IF op = 'API-C-05' AND NOT p_reviewer = ANY(eligible) THEN
        RETURN decision.refused(403, 'forbidden', CASE decision.independence(t, p_reviewer, parties || actor.user_id)
                                                  WHEN 'conflict' THEN 'separation_of_duties' ELSE 'forbidden' END);
    ELSIF op = 'API-C-07' AND cardinality(eligible) > 0 THEN
        RETURN decision.refused(409, 'state_conflict');
    END IF;
    IF receipt.revision IS NULL THEN
        happened := clock_timestamp();
        next_revision := (opened->>'revision')::bigint + 1;
        next_status := CASE op WHEN 'API-C-05' THEN 'pending_review' ELSE 'pending_reviewer' END;
        tag := format('%s:%s:%s', opened->>'version', number, next_revision);
        IF NOT (opened->>'opened')::boolean THEN
            INSERT INTO decision.review_cycle (tenant_id, recommendation_id, cycle, draft_sha256, evidence_link_id,
                                               effective_version)
            VALUES (t, rec, 1, opened->>'draft_sha256', (opened->>'link')::uuid, (opened->>'version')::bigint);
        END IF;
        IF op = 'API-C-05' THEN
            SELECT coalesce(max(a.sequence), 0) + 1 INTO sequence FROM decision.review_assignment a
            WHERE (a.tenant_id, a.recommendation_id, a.cycle) = (t, rec, number);
            INSERT INTO decision.review_assignment (tenant_id, recommendation_id, cycle, sequence, reviewer_id, assigned_by)
            VALUES (t, rec, number, sequence, p_reviewer, actor.user_id);
        ELSE
            escalation := gen_random_uuid();
            INSERT INTO decision.escalation (tenant_id, id, recommendation_id, cycle, reason_code, raised_by)
            VALUES (t, escalation, rec, number, 'no_eligible_reviewer', actor.user_id);
        END IF;
        event_id := decision.loop_audit(t, actor.user_id, actor.active_role,
            CASE op WHEN 'API-C-05' THEN 'review.assigned' ELSE 'escalation.raised' END, 'R16', rec,
            CASE op WHEN 'API-C-05' THEN 'U' ELSE 'C' END, happened, escalation::text,
            CASE op WHEN 'API-C-07' THEN 'no_eligible_reviewer' END, CASE op WHEN 'API-C-05' THEN 'clear' END,
            p_versions => ARRAY[tag]);
        INSERT INTO decision.review_coordination_command (
            tenant_id, recommendation_id, cycle, revision, actor_id, operation, idempotency_key, request_version,
            reviewer_id, assignment_sequence, escalation_id, status, audit_event_id)
        VALUES (t, rec, number, next_revision, actor.user_id, op, key, if_match, p_reviewer, sequence, escalation,
                next_status, event_id);
    ELSE
        next_revision := receipt.revision; next_status := receipt.status; escalation := receipt.escalation_id;
    END IF;
    RETURN jsonb_build_object(
        'replayed', receipt.revision IS NOT NULL,
        'etag', format('"%s:%s:%s"', opened->>'version', number, next_revision),
        'body', CASE op WHEN 'API-C-05'
            THEN decision.recommendation_view(opened, next_status, (opened->>'version')::bigint)
            ELSE jsonb_build_object('id', escalation, 'artifact_type', 'recommendation', 'artifact_id', rec::uuid,
                                    'state', 'pending_reviewer', 'kind', 'no_eligible_reviewer') END);
END $$;

-- A note as the application accepts it: visible text of at most 1,000 characters, without control,
-- format or private-use characters.
CREATE FUNCTION decision.note_permitted(p_note text) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT coalesce(length(p_note) <= 1000
        AND p_note ~ '[^\u0009-\u000D\u001C-\u0020\u0085\u00A0\u1680\u2000-\u200A\u2028\u2029\u202F\u205F\u3000]'
        AND p_note !~ ('[\u0001-\u001F\u007F-\u009F\u00AD\u0600-\u0605\u061C\u06DD\u070F\u0890\u0891\u08E2\u180E'
            || '\u200B-\u200F\u202A-\u202E\u2060-\u2064\u2066-\u206F\uE000-\uF8FF\uFEFF\uFFF9-\uFFFB'
            || '\U000110BD\U000110CD\U00013430-\U0001343F\U0001BCA0-\U0001BCA3\U0001D173-\U0001D17A'
            || '\U000E0001\U000E0020-\U000E007F\U000F0000-\U0010FFFF]'), false)
$$;

-- Whether storage holds the fact that a C-10 code states about the current decision. The caller
-- holds the lock on the recommendation, which C-11 and C-16 also take, so neither an action nor a
-- follow-up can appear meanwhile.
CREATE FUNCTION decision.loop_reason_holds(opened jsonb, p_event text, p_code text) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    WITH loop AS (
        SELECT h.tenant_id, h.recommendation_id, h.review_cycle, h.id AS review_id, h.decision FROM decision.review h
        WHERE (h.tenant_id, h.id) = ((opened->>'tenant_id')::uuid, (opened->>'review_id')::uuid)
    ), action AS (
        SELECT a.* FROM decision.corrective_action a
        JOIN loop ON (loop.tenant_id, loop.recommendation_id) = (a.tenant_id, a.recommendation_id)
    ), follow_up AS (
        SELECT f.*, o.follow_up_id IS NOT NULL AS recorded,
               -- It was measured inside the window, or the window has ended without that.
               o.label = 'descriptive' OR o.follow_up_id IS NOT NULL
                   AND f.window_end < (clock_timestamp() AT TIME ZONE 'UTC')::date AS completed
        FROM decision.follow_up f
        JOIN action ON (action.tenant_id, action.id) = (f.tenant_id, f.action_id)
        LEFT JOIN decision.follow_up_outcome o ON (o.tenant_id, o.follow_up_id) = (f.tenant_id, f.id)
    )
    SELECT coalesce(CASE
        -- Nothing closes a loop that still waits for an outcome, of any cycle. An approved absence is one.
        WHEN p_event = 'close' AND EXISTS (SELECT 1 FROM follow_up WHERE NOT recorded) THEN false
        -- The follow-up that each action declared itself. One of another indicator does not count, nor
        -- does an absence or an inconclusive outcome while its window has not ended.
        WHEN p_code = 'LOOP-FOLLOWUP-RECORDED' THEN
            EXISTS (SELECT 1 FROM action WHERE action.review_id = loop.review_id)
            AND NOT EXISTS (SELECT 1 FROM action WHERE NOT EXISTS (
                SELECT 1 FROM follow_up f
                WHERE f.completed AND (f.action_id, f.metric_code, f.instrument_version, f.window_start, f.window_end)
                    = (action.id, action.metric_code, action.instrument_version, action.follow_up_start,
                       action.follow_up_end)))
        WHEN p_code = 'LOOP-DRAFT-REJECTED' THEN loop.decision = 'reject'
        -- The reviewed draft is current and has its feedback evidence (FR-018), or a record that
        -- there is none. No action exists in any cycle, and so no follow-up either.
        WHEN p_code = 'LOOP-NO-ACTION-NEEDED' THEN loop.decision IN ('accept', 'modify')
            AND NOT (opened->>'stale')::boolean AND opened->>'link' IS NOT NULL
            AND NOT EXISTS (SELECT 1 FROM action)
        WHEN p_code = 'LOOP-DECISION-RECONSIDERED' THEN true
        WHEN p_code = 'LOOP-ESCALATED-REVIEW' THEN EXISTS (
            SELECT 1 FROM decision.escalation e
            WHERE (e.tenant_id, e.recommendation_id, e.cycle)
                = (loop.tenant_id, loop.recommendation_id, loop.review_cycle)) END, false)
    FROM loop
$$;

-- Storage keeps an approved code together with its decision or event, its note and its catalogue
-- version, whoever writes it. The guards of 026 and 044 prove the rest of the same audit event.
CREATE FUNCTION decision.guard_approved_reason() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE used record; entry decision.review_reason_code; trail audit.audit_event;
BEGIN
    IF TG_TABLE_NAME = 'review_publication' THEN
        SELECT 'API-C-06' AS operation, h.decision AS action, why.reason_code AS code, why.reason_note AS note,
               NEW.audit_event_id AS audited, h.id AS made, 4 AS place INTO used
        FROM decision.review h
        JOIN decision.review_reason why ON (why.tenant_id, why.review_id) = (h.tenant_id, h.id)
        WHERE (h.tenant_id, h.id) = (NEW.tenant_id, NEW.review_id);
    ELSE
        SELECT 'API-C-10' AS operation, NEW.event AS action, NEW.reason_code AS code, c.reason_note AS note,
               c.audit_event_id AS audited, NEW.id AS made, 3 AS place INTO used
        FROM decision.decision_loop_command c
        WHERE (c.tenant_id, c.loop_event_id) = (NEW.tenant_id, NEW.id);
    END IF;
    SELECT * INTO trail FROM audit.audit_event e WHERE (e.tenant_id, e.id) = (NEW.tenant_id, used.audited);
    SELECT * INTO entry FROM decision.review_reason_code c
    WHERE (c.operation, c.action, c.code) = (used.operation, used.action, used.code);
    IF (CASE
        WHEN entry.code IS NOT NULL THEN trail.reason_code = used.code
            AND trail.versions[used.place:] = ARRAY[entry.catalogue_id || ':' || entry.catalogue_version]
            AND CASE WHEN used.note IS NULL THEN NOT entry.note_required
                     ELSE decision.note_permitted(used.note) AND trail.justification_ref = used.made END
        -- A code outside the catalogue claims no catalogue version.
        ELSE NOT EXISTS (SELECT 1 FROM decision.review_reason_code c WHERE c.code = used.code)
            AND trail.versions[used.place:] = '{}' END) IS NOT TRUE THEN
        RAISE EXCEPTION 'The reason does not match its approved catalogue entry' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
-- Triggers fire by name, so the guards of 026 and 044 answer first.
CREATE TRIGGER review_publication_reason BEFORE INSERT ON decision.review_publication
    FOR EACH ROW EXECUTE FUNCTION decision.guard_approved_reason();
CREATE TRIGGER reason_approved BEFORE INSERT ON decision.decision_loop_event
    FOR EACH ROW EXECUTE FUNCTION decision.guard_approved_reason();

-- The shared part of C-06 and C-10: a code that is approved for exactly this decision or event,
-- its justification where one is required, the fact it states, and an independent reviewer.
CREATE FUNCTION decision.check_reviewer(
    opened jsonb, op text, p_action text, p_code text, p_note text
) RETURNS jsonb LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE entry decision.review_reason_code; standing text;
BEGIN
    SELECT * INTO entry FROM decision.review_reason_code c
    WHERE (c.operation, c.action, c.code) = (op, p_action, p_code);
    IF NOT FOUND OR p_note IS NULL AND entry.note_required
       OR p_note IS NOT NULL AND NOT decision.note_permitted(p_note) THEN
        RETURN decision.refused(422, 'validation_failed');
    ELSIF op = 'API-C-10' AND decision.loop_reason_holds(opened, p_action, p_code) IS NOT TRUE THEN
        RETURN decision.refused(409, 'state_conflict');
    END IF;
    standing := decision.independence(
        (opened->>'tenant_id')::uuid, (opened->>'user_id')::uuid, decision.parties(opened));
    RETURN CASE standing WHEN 'clear' THEN jsonb_build_object(
            'catalogue', entry.catalogue_id || ':' || entry.catalogue_version)
        WHEN 'conflict' THEN decision.refused(403, 'forbidden', 'separation_of_duties')
        ELSE decision.refused(503, 'unavailable', 'review_authority_unavailable') END;
END $$;

-- C-06: the assigned reviewer's decision. The guards of 020 and 026 check the snapshot again.
CREATE FUNCTION app.m09_decide_review(
    proof text, csrf text, p_id uuid, if_match text, p_decision text, p_draft text, p_code text, p_note text,
    p_en text, p_ar text
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE opened jsonb; checked jsonb; t uuid; reviewer uuid; rec text; number integer; made uuid := gen_random_uuid();
        happened timestamptz; event_id text; binding record;
BEGIN
    opened := decision.open_loop(proof, csrf, 'API-C-06', p_id);
    IF opened ? 'refused' THEN
        RETURN opened;
    ELSIF coalesce(if_match, '') = '' THEN
        RETURN decision.refused(428, 'precondition_required');
    ELSIF p_decision IS NULL OR p_decision NOT IN ('accept', 'modify', 'reject')
       OR (p_decision = 'modify') <> (p_en IS NOT NULL) OR (p_en IS NULL) <> (p_ar IS NULL) THEN
        RETURN decision.refused(422, 'validation_failed');
    ELSIF if_match <> format('"%s"', opened->>'version') OR p_draft IS DISTINCT FROM opened->>'draft_sha256' THEN
        RETURN decision.refused(412, 'precondition_failed');
    ELSIF (opened->>'stale')::boolean OR opened->>'status' <> 'pending_review' OR opened->>'review_id' IS NOT NULL THEN
        RETURN decision.refused(409, 'state_conflict');
    -- Changed wording needs the same approval as a rule's wording (OD-20).
    ELSIF p_en IS NOT NULL AND NOT decision.reference_wording(
            jsonb_build_object('template_en', p_en, 'template_ar', p_ar)) THEN
        RETURN decision.refused(422, 'validation_failed', 'wording_not_permitted');
    END IF;
    checked := decision.check_reviewer(opened, 'API-C-06', p_decision, p_code, p_note);
    IF checked ? 'refused' THEN
        RETURN checked;
    END IF;
    t := (opened->>'tenant_id')::uuid; reviewer := (opened->>'user_id')::uuid;
    rec := opened->>'recommendation_id'; number := (opened->>'cycle')::integer; happened := clock_timestamp();
    SELECT e.id, e.person_id INTO binding FROM int001_private.identity_staff_binding_event e
    WHERE (e.tenant_id, e.account_id) = (t, reviewer) ORDER BY e.revision DESC LIMIT 1;
    INSERT INTO decision.review (tenant_id, id, recommendation_id, review_cycle, assignment_sequence, reviewer_id,
                                 decision, decided_at)
    SELECT t, made, rec, number, max(a.sequence), reviewer, p_decision, happened FROM decision.review_assignment a
    WHERE (a.tenant_id, a.recommendation_id, a.cycle) = (t, rec, number);
    INSERT INTO decision.review_reason (tenant_id, review_id, reason_code, reason_note, modified_text_en, modified_text_ar)
    VALUES (t, made, p_code, p_note, p_en, p_ar);
    event_id := decision.loop_audit(t, reviewer, opened->>'role', 'review.decided', 'R17', rec, 'A', happened,
        made::text, p_code, 'clear', made,
        ARRAY[opened->>'draft_sha256', opened->>'version', number::text, checked->>'catalogue']);
    INSERT INTO decision.review_publication (
        tenant_id, review_id, recommendation_id, review_cycle, reviewer_id, person_id, binding_id, draft_sha256,
        effective_version, evidence_link_id, evidence_sha256, run_id, audit_event_id)
    VALUES (t, made, rec, number, reviewer, binding.person_id, binding.id, opened->>'draft_sha256',
            (opened->>'version')::bigint, (opened->>'link')::uuid,
            encode(sha256(convert_to(format('["%s",%s,"%s"]', opened->>'draft_sha256',
                coalesce('"' || (opened->>'link') || '"', 'null'), opened->>'run_id'), 'UTF8')), 'hex'),
            (opened->>'run_id')::uuid, event_id);
    -- The tag that C-10 takes next. Earlier cycles may already have loop events.
    RETURN jsonb_build_object('etag', format('"%s:%s:%s"', opened->>'version', number, (
        SELECT coalesce(max(c.sequence), 0) FROM decision.decision_loop_command c
        WHERE (c.tenant_id, c.recommendation_id) = (t, rec))), 'body', jsonb_build_object(
        'id', made, 'recommendation_id', rec::uuid, 'decision', p_decision, 'draft_sha256', opened->>'draft_sha256',
        'reason_ref', made, 'coi_result', 'clear', 'reviewer_role', opened->>'role',
        'decided_at', to_char(happened AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')));
END $$;

-- C-10: close a decided loop, or reopen it in the next review cycle.
CREATE FUNCTION app.m09_record_loop_event(
    proof text, csrf text, p_id uuid, if_match text, p_event text, p_code text, p_note text
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE opened jsonb; checked jsonb; t uuid; reviewer uuid; rec text; number integer; made uuid := gen_random_uuid();
        happened timestamptz; event_id text; binding record; previous record; next_sequence bigint;
BEGIN
    opened := decision.open_loop(proof, csrf, 'API-C-10', p_id);
    IF opened ? 'refused' THEN
        RETURN opened;
    ELSIF coalesce(if_match, '') = '' THEN
        RETURN decision.refused(428, 'precondition_required');
    ELSIF p_event IS NULL OR p_event NOT IN ('close', 'reopen') THEN
        RETURN decision.refused(422, 'validation_failed');
    END IF;
    t := (opened->>'tenant_id')::uuid; reviewer := (opened->>'user_id')::uuid;
    rec := opened->>'recommendation_id'; number := (opened->>'cycle')::integer;
    SELECT c.sequence, e.event INTO previous FROM decision.decision_loop_command c
    JOIN decision.decision_loop_event e ON (e.tenant_id, e.id) = (c.tenant_id, c.loop_event_id)
    WHERE (c.tenant_id, c.recommendation_id) = (t, rec) ORDER BY c.sequence DESC LIMIT 1;
    next_sequence := coalesce(previous.sequence, 0) + 1;
    IF if_match <> format('"%s:%s:%s"', opened->>'version', number, next_sequence - 1) THEN
        RETURN decision.refused(412, 'precondition_failed');
    -- A stale result needs a new draft from its corrected run, not another cycle of this one.
    ELSIF opened->>'review_id' IS NULL OR (p_event = 'reopen') <> (coalesce(previous.event, 'reopen') = 'close')
       OR p_event = 'reopen' AND (opened->>'stale')::boolean THEN
        RETURN decision.refused(409, 'state_conflict');
    END IF;
    checked := decision.check_reviewer(opened, 'API-C-10', p_event, p_code, p_note);
    IF checked ? 'refused' THEN
        RETURN checked;
    END IF;
    happened := clock_timestamp();
    SELECT e.id, e.person_id INTO binding FROM int001_private.identity_staff_binding_event e
    WHERE (e.tenant_id, e.account_id) = (t, reviewer) ORDER BY e.revision DESC LIMIT 1;
    event_id := decision.loop_audit(t, reviewer, opened->>'role',
        CASE p_event WHEN 'close' THEN 'loop.closed' ELSE 'loop.reopened' END, 'R17', rec, 'A', happened, made::text,
        p_code, 'clear', CASE WHEN p_note IS NOT NULL THEN made END,
        ARRAY[opened->>'version', number::text, checked->>'catalogue']);
    INSERT INTO decision.decision_loop_command (
        tenant_id, loop_event_id, recommendation_id, sequence, review_id, actor_role, person_id, binding_id,
        reason_note, audit_event_id)
    VALUES (t, made, rec, next_sequence, (opened->>'review_id')::uuid, opened->>'role', binding.person_id, binding.id,
            p_note, event_id);
    INSERT INTO decision.decision_loop_event (
        tenant_id, id, recommendation_id, review_cycle, effective_version, event, reason_code, recorded_by, recorded_at)
    VALUES (t, made, rec, number, (opened->>'version')::bigint, p_event, p_code, reviewer, happened);
    IF p_event = 'reopen' THEN
        INSERT INTO decision.review_cycle_opening (tenant_id, recommendation_id, cycle, loop_event_id, previous_review_id)
        VALUES (t, rec, number + 1, made, (opened->>'review_id')::uuid);
        INSERT INTO decision.review_cycle (tenant_id, recommendation_id, cycle, draft_sha256, evidence_link_id,
                                           effective_version)
        VALUES (t, rec, number + 1, opened->>'draft_sha256', (opened->>'link')::uuid, (opened->>'version')::bigint);
        number := number + 1;
    END IF;
    RETURN jsonb_build_object('etag', format('"%s:%s:%s"', opened->>'version', number, next_sequence),
        'body', jsonb_build_object('id', made, 'event', p_event, 'decided_by_role', opened->>'role',
            'at', to_char(happened AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')));
END $$;

CREATE FUNCTION decision.action_view(a decision.corrective_action, summary boolean) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('id', a.id, 'state', 'open',
                              'overdue', a.due_date < (clock_timestamp() AT TIME ZONE 'UTC')::date)
        || CASE WHEN summary THEN '{}'::jsonb ELSE jsonb_build_object(
            'review_id', a.review_id, 'owner_user_id', a.owner_id, 'due_date', a.due_date, 'version', 1,
            'indicator', jsonb_strip_nulls(jsonb_build_object(
                'metric_code', a.metric_code, 'instrument_version_id', a.instrument_version,
                'skill_version_id', a.skill_version, 'target_version_id', a.target_version))) END
$$;

-- C-11: one action from the current accepted or modified decision of an independent reviewer.
-- An indicator without a stored value is accepted like any other, as in C-16.
CREATE FUNCTION app.m09_create_action(
    proof text, csrf text, p_review uuid, key uuid, p_digest text, p_owner uuid, p_due date, p_basis text,
    p_metric text, p_stated jsonb, p_start date, p_end date
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; opened jsonb; t uuid; receipt record; published record; definitions jsonb; standing text;
        made decision.corrective_action; new_id uuid := gen_random_uuid(); happened timestamptz; event_id text;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    PERFORM pg_advisory_xact_lock(hashtextextended(
        format('%s:%s:API-C-11:%s', actor.tenant_id, actor.user_id, key), 41));
    opened := decision.open_loop(proof, csrf, 'API-C-11', p_review);
    IF opened ? 'refused' THEN
        RETURN opened;
    ELSIF key IS NULL OR p_digest IS NULL OR p_owner IS NULL OR p_due IS NULL OR p_metric IS NULL
       OR p_start IS NULL OR p_end IS NULL OR p_end < p_start OR length(p_basis) > 1000
       OR p_stated - ARRAY['instruments', 'skills', 'targets'] IS DISTINCT FROM '{}'::jsonb
       OR p_stated->>'instruments' IS NULL OR p_metric NOT IN (
            'improvement_pp', 'improvement_raw', 'pair_coverage_pct', 'evidence_coverage_pct', 'attainment_pct',
            'mean_post_pct', 'mean_gap_pp') THEN
        RETURN decision.refused(422, 'validation_failed');
    END IF;
    t := (opened->>'tenant_id')::uuid;
    SELECT c.request_sha256, c.action_id INTO receipt FROM decision.corrective_action_command c
    WHERE (c.tenant_id, c.actor_id, c.idempotency_key) = (t, actor.user_id, key::text);
    IF FOUND THEN
        IF receipt.request_sha256 <> p_digest THEN
            RETURN decision.refused(409, 'idempotency_key_reused');
        END IF;
        SELECT * INTO made FROM decision.corrective_action a WHERE (a.tenant_id, a.id) = (t, receipt.action_id);
        RETURN jsonb_build_object('body', decision.action_view(made, false), 'replayed', true);
    ELSIF p_start <= (clock_timestamp() AT TIME ZONE 'UTC')::date THEN
        -- C-16 declares a follow-up only before its window, so this action could never have one.
        RETURN jsonb_set(decision.refused(422, 'validation_failed'), '{refused,errors}',
                         '[{"pointer": "/follow_up_window/start", "code": "out_of_range"}]');
    END IF;
    SELECT p.*, h.decision, event.actor_role INTO published FROM decision.review_publication p
    JOIN decision.review h ON (h.tenant_id, h.id) = (p.tenant_id, p.review_id)
    JOIN audit.audit_event event ON (event.tenant_id, event.id) = (p.tenant_id, p.audit_event_id)
    WHERE (p.tenant_id, p.review_id) = (t, p_review);
    -- A closed loop takes no new action. Its reopening starts the next review cycle.
    IF (opened->>'stale')::boolean OR published.decision NOT IN ('accept', 'modify')
       OR (opened->>'review_id')::uuid IS DISTINCT FROM p_review OR coalesce((
            SELECT e.event FROM decision.decision_loop_command c
            JOIN decision.decision_loop_event e ON (e.tenant_id, e.id) = (c.tenant_id, c.loop_event_id)
            WHERE (c.tenant_id, c.recommendation_id) = (t, published.recommendation_id)
            ORDER BY c.sequence DESC LIMIT 1), 'reopen') = 'close' THEN
        RETURN decision.refused(409, 'state_conflict');
    END IF;
    standing := decision.independence(t, published.reviewer_id, decision.parties(opened));
    IF standing <> 'clear' OR decision.reviewer_role(t, published.reviewer_id, (opened->>'program_id')::uuid,
            (opened->>'cohort_id')::uuid, (opened->>'group_id')::uuid, published.actor_role) IS NULL
       OR published.binding_id IS DISTINCT FROM (
            SELECT e.id FROM int001_private.identity_staff_binding_event e
            WHERE (e.tenant_id, e.account_id) = (t, published.reviewer_id) ORDER BY e.revision DESC LIMIT 1) THEN
        RETURN decision.refused(409, 'state_conflict',
            CASE standing WHEN 'conflict' THEN 'separation_of_duties' ELSE 'state_conflict' END);
    ELSIF NOT EXISTS (
        SELECT 1 FROM core.staff_assignment s
        JOIN core.user_account u ON (u.tenant_id, u.id) = (s.tenant_id, s.user_id) AND u.active
        WHERE (s.tenant_id, s.user_id, s.program_id, s.cohort_id)
            = (t, p_owner, (opened->>'program_id')::uuid, (opened->>'cohort_id')::uuid)
          AND (s.group_id IS NULL OR s.group_id = (opened->>'group_id')::uuid)
          AND s.duty IN ('manager', 'trainer', 'me') AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()) THEN
        RETURN decision.refused(422, 'validation_failed');
    END IF;
    SELECT e.definitions INTO definitions FROM measure.follow_up_evidence(t, published.run_id) e;
    IF definitions IS NULL OR EXISTS (SELECT 1 FROM jsonb_each_text(p_stated) stated
                                      WHERE stated.value IS DISTINCT FROM definitions->stated.key->>'id') THEN
        RETURN decision.refused(422, 'validation_failed', 'indicator_version_mismatch');
    END IF;
    happened := clock_timestamp();
    event_id := decision.loop_audit(t, actor.user_id, actor.active_role, 'action.created', 'R18', new_id::text, 'C',
        happened, new_id::text, p_versions => ARRAY[published.review_cycle::text, published.effective_version::text]
            || ARRAY(SELECT stated.value FROM jsonb_each_text(p_stated) stated ORDER BY stated.key));
    INSERT INTO decision.corrective_action_command (
        tenant_id, actor_id, idempotency_key, request_sha256, action_id, review_id, basis, overdue_on_create,
        audit_event_id)
    VALUES (t, actor.user_id, key::text, p_digest, new_id, p_review, p_basis,
            p_due < (happened AT TIME ZONE 'UTC')::date, event_id);
    INSERT INTO decision.corrective_action (
        tenant_id, id, program_id, cohort_id, group_id, recommendation_id, review_id, review_cycle, effective_version,
        draft_sha256, evidence_link_id, run_id, owner_id, due_date, metric_code, instrument_version, skill_version,
        target_version, follow_up_start, follow_up_end)
    VALUES (t, new_id, (opened->>'program_id')::uuid, (opened->>'cohort_id')::uuid, (opened->>'group_id')::uuid,
            published.recommendation_id, p_review, published.review_cycle, published.effective_version,
            published.draft_sha256, published.evidence_link_id, published.run_id, p_owner, p_due, p_metric,
            p_stated->>'instruments', p_stated->>'skills', p_stated->>'targets', p_start, p_end)
    RETURNING * INTO made;
    RETURN jsonb_build_object('body', decision.action_view(made, false), 'replayed', false);
END $$;

-- The caller's own duty over a group: 'institution', 'cohort', 'group' or NULL.
CREATE FUNCTION decision.action_level(proof text, p_role text, p_program uuid, p_cohort uuid, p_group uuid)
RETURNS text LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT CASE p_role
        WHEN 'OrgAdmin' THEN 'institution'
        WHEN 'TrainingManager' THEN decision.staff_level(proof, p_program, p_cohort, p_group, 'manager')
        WHEN 'Trainer' THEN decision.staff_level(proof, p_program, p_cohort, p_group, 'trainer')
        WHEN 'MEOfficer' THEN decision.staff_level(proof, p_program, p_cohort, p_group, 'me')
        WHEN 'ExpertApprover' THEN decision.staff_level(proof, p_program, p_cohort, p_group, 'reviewer', 'cohort') END
$$;

-- C-12, first step: the scopes that hold actions and that the caller's own duty covers.
CREATE FUNCTION app.m09_action_scopes(proof text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Corrective actions unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN decision.refused(401, 'unauthenticated');
    ELSIF actor.active_role NOT IN ('OrgAdmin', 'TrainingManager', 'Trainer', 'MEOfficer', 'ExpertApprover') THEN
        RETURN decision.refused(403, 'forbidden');
    ELSIF actor.active_role = 'OrgAdmin' THEN
        RETURN jsonb_build_object('scopes', '[]'::jsonb);
    END IF;
    RETURN jsonb_build_object('scopes', coalesce((
        SELECT jsonb_agg(to_jsonb(held)) FROM (
            SELECT s.*, decision.action_level(proof, actor.active_role, s.program_id, s.cohort_id, s.group_id) AS level
            FROM (SELECT DISTINCT a.program_id, a.cohort_id, a.group_id FROM decision.corrective_action a
                  WHERE a.tenant_id = actor.tenant_id) s) held
        WHERE held.level IS NOT NULL), '[]'::jsonb));
END $$;

-- C-12, second step: p_scopes are those that the M02 policy permitted. Each is checked again.
CREATE FUNCTION app.m09_list_actions(
    proof text, p_scopes jsonb, p_state text, p_overdue boolean, p_own boolean, p_after uuid, p_limit integer
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; summary boolean; held jsonb;
BEGIN
    IF session_user <> 'qisha_app' OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 201 THEN
        RAISE EXCEPTION 'Corrective actions unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN decision.refused(401, 'unauthenticated');
    END IF;
    summary := actor.active_role = 'OrgAdmin';
    SELECT coalesce(jsonb_agg(scope.value), '[]'::jsonb) INTO held FROM jsonb_array_elements(p_scopes) scope
    WHERE NOT summary AND decision.action_level(proof, actor.active_role, (scope.value->>'program_id')::uuid,
        (scope.value->>'cohort_id')::uuid, (scope.value->>'group_id')::uuid) IS NOT NULL;
    RETURN jsonb_build_object('data', coalesce((
        SELECT jsonb_agg(decision.action_view(listed.a, summary) ORDER BY (listed.a).id) FROM (
            SELECT a FROM decision.corrective_action a
            WHERE a.tenant_id = actor.tenant_id AND (p_after IS NULL OR a.id > p_after)
              AND (summary OR EXISTS (
                  SELECT 1 FROM jsonb_to_recordset(held) h(program_id uuid, cohort_id uuid, group_id uuid)
                  WHERE (h.program_id, h.cohort_id, h.group_id) = (a.program_id, a.cohort_id, a.group_id)))
              AND (p_state IS NULL OR p_state = 'open') AND (NOT coalesce(p_own, false) OR a.owner_id = actor.user_id)
              AND (p_overdue IS NULL OR p_overdue = (a.due_date < (clock_timestamp() AT TIME ZONE 'UTC')::date))
            ORDER BY a.id LIMIT p_limit) listed), '[]'::jsonb));
END $$;

-- C-13. An unknown, foreign or out-of-scope action gives the same not_found.
CREATE FUNCTION app.m09_read_action(proof text, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; a decision.corrective_action; level text;
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Corrective actions unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN decision.refused(401, 'unauthenticated');
    END IF;
    SELECT * INTO a FROM decision.corrective_action x WHERE (x.tenant_id, x.id) = (actor.tenant_id, p_id);
    IF FOUND THEN
        level := decision.action_level(proof, actor.active_role, a.program_id, a.cohort_id, a.group_id);
    END IF;
    IF level IS NULL THEN
        RETURN decision.refused(404, 'not_found');
    END IF;
    RETURN jsonb_build_object('tenant_id', a.tenant_id, 'program_id', a.program_id, 'cohort_id', a.cohort_id,
        'group_id', a.group_id, 'level', level, 'body', decision.action_view(a, level = 'institution'));
END $$;

-- C-02 and C-03 read drafts (R16). A decision is R17, which the access matrix gives nobody to
-- read, so a draft whose current review cycle is decided is as unknown as an unreleased one.
CREATE FUNCTION decision.reader_refusal(proof text) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Recommendations unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    RETURN CASE WHEN NOT FOUND THEN decision.refused(401, 'unauthenticated')
        WHEN actor.active_role NOT IN ('TrainingManager', 'Trainer', 'MEOfficer', 'ExpertApprover')
            THEN decision.refused(403, 'forbidden') END;
END $$;

-- The caller's reading authority over one group, or NULL. A delegated reviewer without a duty
-- of their own role reads only the drafts that are assigned to them.
CREATE FUNCTION decision.draft_scope(proof text, p_program uuid, p_cohort uuid, p_group uuid) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record; level text; delegated boolean := false;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    level := decision.action_level(proof, actor.active_role, p_program, p_cohort, p_group);
    IF level IS NULL AND actor.active_role IN ('TrainingManager', 'MEOfficer') AND decision.reviewer_role(
            actor.tenant_id, actor.user_id, p_program, p_cohort, p_group, actor.active_role) IS NOT NULL THEN
        level := decision.staff_level(proof, p_program, p_cohort, p_group, 'reviewer', 'cohort');
        delegated := true;
    END IF;
    RETURN CASE WHEN level IS NOT NULL THEN jsonb_strip_nulls(jsonb_build_object(
        'program_id', p_program, 'cohort_id', p_cohort, 'group_id', p_group, 'level', level,
        'duty', CASE WHEN delegated THEN 'reviewer' END, 'assigned_only', delegated)) END;
END $$;

-- The undecided review cycle of a draft on a current run with a released metric, or NULL.
CREATE FUNCTION decision.draft_state(t uuid, p_recommendation text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object(
        'program_id', run.program_id, 'cohort_id', run.cohort_id, 'group_id', run.group_id,
        'metric', rule.content->>'metric', 'status', coalesce(latest.status, r.state),
        'cycle', coalesce(head.cycle, 1), 'revision', coalesce(latest.revision, 0),
        'reviewer', CASE WHEN latest.status = 'pending_review' THEN latest.reviewer_id END,
        'version', r.version + (link.id IS NOT NULL)::integer,
        'feedback', CASE link.kind WHEN 'theme_aggregate' THEN 'linked' ELSE link.kind END)
    FROM decision.recommendation r
    JOIN decision.recommendation_rule_version rule ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
    JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (r.tenant_id, r.run_id)
    LEFT JOIN decision.recommendation_evidence link ON (link.tenant_id, link.recommendation_id) = (r.tenant_id, r.id)
    LEFT JOIN LATERAL (
        SELECT c.cycle FROM decision.review_cycle c WHERE (c.tenant_id, c.recommendation_id) = (r.tenant_id, r.id)
        ORDER BY c.cycle DESC LIMIT 1) head ON true
    LEFT JOIN LATERAL (
        SELECT c.status, c.revision, c.reviewer_id FROM decision.review_coordination_command c
        WHERE (c.tenant_id, c.recommendation_id, c.cycle) = (r.tenant_id, r.id, head.cycle)
        ORDER BY c.revision DESC LIMIT 1) latest ON true
    WHERE (r.tenant_id, r.id) = (t, p_recommendation) AND r.state IN ('draft', 'pending_review')
      AND NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id, e.run_id) = (t, run.id))
      AND NOT EXISTS (SELECT 1 FROM decision.review h
                      WHERE (h.tenant_id, h.recommendation_id, h.review_cycle) = (t, r.id, head.cycle))
      AND m11_private.metric_released(t, run.id, rule.content->>'metric')
$$;

CREATE FUNCTION decision.draft_view(r decision.recommendation, state jsonb) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object(
        'id', r.id::uuid, 'state', state->>'status', 'version', (state->>'version')::bigint,
        'claim_type', 'descriptive', 'draft_sha256', r.draft_sha256, 'rule_version_id', r.rule_id,
        'run_id', r.run_id, 'assigned_reviewer_role', decision.reviewer_role(
            r.tenant_id, (state->>'reviewer')::uuid, (state->>'program_id')::uuid, (state->>'cohort_id')::uuid,
            (state->>'group_id')::uuid))
$$;

-- The draft's own metric, both coverages and the missing count (FR-012, FR-015), as exact text.
-- NULL stands for a figure that M11 has not released. One without a value has no entry.
CREATE FUNCTION decision.released_metrics(t uuid, p_run uuid, p_metric text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH source AS MATERIALIZED (SELECT e.result FROM measure.follow_up_evidence(t, p_run) e), figure AS (
        SELECT need.metric, m11_private.metric_released(t, p_run, need.metric) AS released,
               decision.exact_text(decision.exact_value(measure.manifest_field(source.result, need.metric))) AS value
        FROM source CROSS JOIN (
            SELECT DISTINCT unnest(ARRAY['pair_coverage_pct', 'evidence_coverage_pct', p_metric]) AS metric) need
        UNION ALL
        -- A derived count follows M11's rule: the difference itself must reach the floor.
        SELECT 'missing_or_insufficient', m11_private.metric_released(t, p_run, 'evidence_coverage_pct')
                   AND (measure.manifest_field(source.result, 'missing_or_insufficient')#>>'{}')::integer >= 5,
               measure.manifest_field(source.result, 'missing_or_insufficient')#>>'{}'
        FROM source WHERE measure.manifest_field(source.result, 'missing_or_insufficient') <> 'null'
    )
    SELECT jsonb_object_agg(metric, CASE WHEN released THEN value END) FROM figure
    WHERE released IS NOT TRUE OR value IS NOT NULL
$$;

-- C-02, first step: the groups with runs that the caller may read. A cohort outside the
-- caller's own duties is unknown, whether or not it holds a draft.
CREATE FUNCTION app.m09_recommendation_scopes(proof text, p_cohort uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; refusal jsonb := decision.reader_refusal(proof);
BEGIN
    IF refusal IS NOT NULL THEN
        RETURN refusal;
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF p_cohort IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM core.staff_assignment s
        WHERE (s.tenant_id, s.user_id, s.cohort_id) = (actor.tenant_id, actor.user_id, p_cohort)
          AND s.duty = ANY(CASE actor.active_role WHEN 'TrainingManager' THEN ARRAY['manager', 'reviewer']
                                                  WHEN 'MEOfficer' THEN ARRAY['me', 'reviewer']
                                                  WHEN 'Trainer' THEN ARRAY['trainer'] ELSE ARRAY['reviewer'] END)
          AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()) THEN
        RETURN decision.refused(404, 'not_found');
    END IF;
    RETURN jsonb_build_object('scopes', coalesce((
        SELECT jsonb_agg(held.scope) FROM (
            SELECT decision.draft_scope(proof, s.program_id, s.cohort_id, s.group_id) AS scope
            FROM (SELECT DISTINCT r.program_id, r.cohort_id, r.group_id FROM measure.calculation_run r
                  WHERE r.tenant_id = actor.tenant_id AND (p_cohort IS NULL OR r.cohort_id = p_cohort)) s) held
        WHERE held.scope IS NOT NULL), '[]'::jsonb));
END $$;

-- C-02, second step: p_scopes are those that the M02 policy permitted. Each is derived again.
CREATE FUNCTION app.m09_list_recommendations(
    proof text, p_scopes jsonb, p_state text, p_assigned boolean, p_after uuid, p_limit integer
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; refusal jsonb := decision.reader_refusal(proof); held jsonb; candidate record; state jsonb;
        data jsonb := '[]';
BEGIN
    IF refusal IS NOT NULL THEN
        RETURN refusal;
    ELSIF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 201 THEN
        RAISE EXCEPTION 'Recommendations unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT coalesce(jsonb_agg(again.scope), '[]'::jsonb) INTO held FROM (
        SELECT decision.draft_scope(proof, (scope.value->>'program_id')::uuid, (scope.value->>'cohort_id')::uuid,
                                    (scope.value->>'group_id')::uuid) AS scope
        FROM jsonb_array_elements(p_scopes) scope) again
    WHERE again.scope IS NOT NULL;
    FOR candidate IN
        SELECT r AS draft, h.assigned_only FROM decision.recommendation r
        JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (r.tenant_id, r.run_id)
        JOIN jsonb_to_recordset(held) h(program_id uuid, cohort_id uuid, group_id uuid, assigned_only boolean)
          ON (h.program_id, h.cohort_id, h.group_id) = (run.program_id, run.cohort_id, run.group_id)
        WHERE r.tenant_id = actor.tenant_id AND r.state IN ('draft', 'pending_review')
          AND (p_after IS NULL OR r.id::uuid > p_after)
        ORDER BY r.id::uuid
    LOOP
        state := decision.draft_state(actor.tenant_id, (candidate.draft).id);
        CONTINUE WHEN state IS NULL OR p_state IS NOT NULL AND state->>'status' <> p_state
            OR (coalesce(p_assigned, false) OR candidate.assigned_only)
               AND (state->>'reviewer')::uuid IS DISTINCT FROM actor.user_id;
        data := data || decision.draft_view(candidate.draft, state);
        EXIT WHEN jsonb_array_length(data) >= p_limit;
    END LOOP;
    RETURN jsonb_build_object('data', data);
END $$;

-- C-03, with the tag that the caller's next command takes: C-06 for the assigned reviewer,
-- C-05 or C-07 for another manager, and C-04 otherwise. The digest never changes under an
-- identifier, so each tag is bound to it.
CREATE FUNCTION app.m09_read_recommendation(proof text, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; refusal jsonb := decision.reader_refusal(proof); r decision.recommendation; state jsonb;
        scope jsonb; metrics jsonb; assigned boolean;
BEGIN
    IF refusal IS NOT NULL THEN
        RETURN refusal;
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT * INTO r FROM decision.recommendation d
    WHERE (d.tenant_id, d.id) = (actor.tenant_id, replace(p_id::text, '-', ''));
    state := decision.draft_state(r.tenant_id, r.id);
    IF state IS NOT NULL THEN
        scope := decision.draft_scope(proof, (state->>'program_id')::uuid, (state->>'cohort_id')::uuid,
                                      (state->>'group_id')::uuid);
        assigned := (state->>'reviewer')::uuid IS NOT DISTINCT FROM actor.user_id;
        metrics := decision.released_metrics(r.tenant_id, r.run_id, state->>'metric');
    END IF;
    -- A draft without its own figure is not reviewable (FR-015).
    IF scope IS NULL OR (scope->>'assigned_only')::boolean AND NOT assigned
       OR metrics->>(state->>'metric') IS NULL THEN
        RETURN decision.refused(404, 'not_found');
    END IF;
    RETURN scope || jsonb_build_object(
        'tenant_id', r.tenant_id, 'status', state->>'status',
        'etag', CASE WHEN actor.active_role = 'TrainingManager' AND NOT assigned
                     THEN format('"%s:%s:%s"', state->>'version', state->>'cycle', state->>'revision')
                     ELSE format('"%s"', state->>'version') END,
        'evidence', jsonb_build_object('metrics', metrics, 'feedback_evidence', state->'feedback'),
        'body', decision.draft_view(r, state) || jsonb_build_object('draft_text', jsonb_build_object(
            'ar', r.evidence->>'template_ar', 'en', r.evidence->>'template_en')));
END $$;

DO $$
DECLARE made regprocedure;
BEGIN
    FOREACH made IN ARRAY ARRAY[
        'm11_private.metric_released(uuid,uuid,text)', 'decision.refused(integer,text,text)',
        'decision.loop_audit(uuid,uuid,text,text,text,text,text,timestamptz,text,text,text,uuid,text[],text)',
        'decision.staff_level(text,uuid,uuid,uuid,text,text)', 'decision.reviewer_role(uuid,uuid,uuid,uuid,uuid,text)',
        'decision.review_parties(uuid,text)', 'decision.independence(uuid,uuid,uuid[])',
        'decision.eligible_reviewers(uuid,uuid,uuid,uuid,uuid[])', 'decision.open_loop(text,text,text,uuid)',
        'decision.parties(jsonb)', 'decision.exact_value(jsonb)', 'decision.exact_text(numeric[])',
        'decision.recommendation_view(jsonb,text,bigint)', 'decision.note_permitted(text)',
        'decision.guard_approved_reason()',
        'decision.loop_reason_holds(jsonb,text,text)',
        'decision.check_reviewer(jsonb,text,text,text,text)',
        'decision.action_view(decision.corrective_action,boolean)', 'decision.action_level(text,text,uuid,uuid,uuid)',
        'app.m09_open_loop(text,text,text,uuid)', 'app.m08_generate(text,text,uuid,uuid,uuid[])',
        'app.m08_link_no_feedback(text,text,uuid,text)', 'app.m08_generation_job(text,uuid)',
        'app.m09_coordinate(text,text,text,uuid,text,text,uuid)',
        'app.m09_decide_review(text,text,uuid,text,text,text,text,text,text,text)',
        'app.m09_record_loop_event(text,text,uuid,text,text,text,text)',
        'app.m09_create_action(text,text,uuid,uuid,text,uuid,date,text,text,jsonb,date,date)',
        'app.m09_action_scopes(text)', 'app.m09_list_actions(text,jsonb,text,boolean,boolean,uuid,integer)',
        'app.m09_read_action(text,uuid)', 'decision.reader_refusal(text)',
        'decision.draft_scope(text,uuid,uuid,uuid)', 'decision.draft_state(uuid,text)',
        'decision.draft_view(decision.recommendation,jsonb)', 'decision.released_metrics(uuid,uuid,text)',
        'app.m09_recommendation_scopes(text,uuid)',
        'app.m09_list_recommendations(text,jsonb,text,boolean,uuid,integer)',
        'app.m09_read_recommendation(text,uuid)']::regprocedure[] LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, qisha_app', made);
        IF made::text LIKE 'app.%' THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO qisha_app', made);
        END IF;
    END LOOP;
END $$;
RESET ROLE;
