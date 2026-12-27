-- Controlled disposable profile: C-16, C-17 and C-18 for the qisha_app login.
-- Requires 030, 041 and 044. The application gets no table access: these functions
-- bind each step to the session proof and check the authority again.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

CREATE FUNCTION decision.follow_up_state(t uuid, p_follow_up uuid) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object(
        'id', f.id, 'action_id', f.action_id, 'baseline_run_id', f.baseline_run_id, 'declared_at', f.declared_at,
        'metric_code', f.metric_code, 'start', f.window_start, 'end', f.window_end,
        'definitions', c.baseline_definitions,
        -- For the label only: C-16 never tells whether the baseline holds a value.
        'comparable', (SELECT measure.result_has(e.result, f.metric_code)
                       FROM measure.follow_up_evidence(f.tenant_id, f.baseline_run_id) e),
        'recorded', EXISTS (
            SELECT 1 FROM decision.follow_up_outcome o WHERE (o.tenant_id, o.follow_up_id) = (f.tenant_id, f.id)))
    FROM decision.follow_up f
    JOIN decision.follow_up_command c ON (c.tenant_id, c.follow_up_id) = (f.tenant_id, f.id)
    WHERE (f.tenant_id, f.id) = (t, p_follow_up)
$$;
REVOKE ALL ON FUNCTION decision.follow_up_state(uuid, uuid) FROM PUBLIC, qisha_app;

-- Authorize the exact group of one action, then lock its recommendation for a write.
-- NULL covers an unknown, foreign, out-of-scope or otherwise refused resource alike.
CREATE FUNCTION decision.open_follow_up(proof text, csrf text, verb text, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record; target uuid := p_id; act decision.corrective_action;
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Follow-up unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND OR verb IS NULL OR verb NOT IN ('C', 'U', 'R')
       OR actor.active_role NOT IN ('TrainingManager', 'Trainer', 'MEOfficer', 'ExpertApprover')
       OR verb <> 'R' AND (actor.active_role <> 'MEOfficer'
                           OR app.int001_csrf_valid(proof, csrf) IS DISTINCT FROM true) THEN
        RETURN NULL;
    END IF;
    IF verb <> 'C' THEN
        SELECT f.action_id INTO target FROM decision.follow_up f WHERE (f.tenant_id, f.id) = (actor.tenant_id, p_id);
    END IF;
    SELECT a.* INTO act FROM decision.corrective_action a
    JOIN decision.corrective_action_command c ON (c.tenant_id, c.action_id) = (a.tenant_id, a.id)
    WHERE (a.tenant_id, a.id) = (actor.tenant_id, target);
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    IF actor.active_role = 'ExpertApprover' THEN
        -- M03 provisions a reviewer for the cohort, never for a group. As in C-06, that
        -- duty counts together with a session role that covers this exact group.
        PERFORM 1 FROM core.staff_assignment s
        WHERE (s.tenant_id, s.user_id, s.program_id, s.cohort_id, s.duty)
            = (actor.tenant_id, actor.user_id, act.program_id, act.cohort_id, 'reviewer')
          AND s.group_id IS NULL AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
        FOR SHARE;
        IF NOT FOUND THEN
            RETURN NULL;
        END IF;
        -- Check again after a lock that may have waited.
        SELECT * INTO actor FROM app.lock_int001_session(proof);
        IF NOT FOUND OR actor.active_role <> 'ExpertApprover' OR NOT EXISTS (
            SELECT 1 FROM int001_private.session_scope(
                actor.tenant_id, actor.session_id, act.program_id, act.cohort_id, act.group_id)
        ) OR NOT EXISTS (
            SELECT 1 FROM core.staff_assignment s
            WHERE (s.tenant_id, s.user_id, s.program_id, s.cohort_id, s.duty)
                = (actor.tenant_id, actor.user_id, act.program_id, act.cohort_id, 'reviewer')
              AND s.group_id IS NULL AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
        ) THEN
            RETURN NULL;
        END IF;
    ELSE BEGIN
        -- The authorizer requires a roster field but does not use it.
        PERFORM measure.authorize_aggregate_scopes(proof, jsonb_build_array(jsonb_build_object(
            'tenant_id', act.tenant_id, 'program_id', act.program_id, 'cohort_id', act.cohort_id,
            'group_id', act.group_id, 'roster_version_id', '00000000-0000-0000-0000-000000000000')));
    EXCEPTION WHEN insufficient_privilege THEN
        RETURN NULL;
    END; END IF;
    IF verb <> 'R' THEN
        PERFORM 1 FROM decision.recommendation r
        WHERE (r.tenant_id, r.id) = (act.tenant_id, act.recommendation_id) FOR UPDATE;
    END IF;
    RETURN jsonb_build_object(
        'tenant_id', act.tenant_id, 'program_id', act.program_id, 'cohort_id', act.cohort_id,
        'group_id', act.group_id, 'action_id', act.id, 'recommendation_id', act.recommendation_id,
        'cycle', act.review_cycle, 'metric_code', act.metric_code,
        'instrument_version_id', act.instrument_version, 'skill_version_id', act.skill_version,
        'target_version_id', act.target_version, 'start', act.follow_up_start, 'end', act.follow_up_end,
        'definitions', (SELECT e.definitions FROM measure.follow_up_evidence(act.tenant_id, act.run_id) e));
END $$;
REVOKE ALL ON FUNCTION decision.open_follow_up(text, text, text, uuid) FROM PUBLIC, qisha_app;

-- First step of every command. A declaration also names its idempotency key, and a
-- write names the run whose evidence M06 has to verify next.
CREATE FUNCTION app.m09_open_follow_up(proof text, csrf text, verb text, p_id uuid, p_run uuid, key uuid)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; act jsonb; receipt jsonb; run jsonb;
BEGIN
    IF key IS NOT NULL THEN
        SELECT * INTO actor FROM app.lock_int001_session(proof);
        PERFORM pg_advisory_xact_lock(hashtextextended(
            format('%s:%s:API-C-16:%s', actor.tenant_id, actor.user_id, key), 43));
    END IF;
    act := decision.open_follow_up(proof, csrf, verb, p_id);
    IF act IS NULL THEN
        RETURN NULL;
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT jsonb_build_object('digest', c.request_sha256,
                              'follow_up', decision.follow_up_state(c.tenant_id, c.follow_up_id)) INTO receipt
    FROM decision.follow_up_command c
    WHERE (c.tenant_id, c.actor_id, c.idempotency_key) = (actor.tenant_id, actor.user_id, key::text);
    SELECT jsonb_build_object(
        'request', jsonb_build_object(
            'tenant_id', r.tenant_id, 'program_id', r.program_id, 'cohort_id', r.cohort_id,
            'group_id', r.group_id, 'roster_version_id', r.roster_version_id, 'run_id', r.id),
        'current', NOT EXISTS (SELECT 1 FROM measure.result_status_event e
                               WHERE (e.tenant_id, e.run_id) = (r.tenant_id, r.id))) INTO run
    FROM measure.calculation_run r
    WHERE (r.tenant_id, r.id) = (actor.tenant_id, p_run)
      AND (r.program_id, r.cohort_id, r.group_id)
        = ((act->>'program_id')::uuid, (act->>'cohort_id')::uuid, (act->>'group_id')::uuid);
    RETURN jsonb_build_object(
        'action', act, 'receipt', receipt, 'run', run, 'now', clock_timestamp(),
        'follow_up', CASE WHEN verb <> 'C' THEN decision.follow_up_state(actor.tenant_id, p_id) END,
        'open_cycle', (act->>'cycle')::integer = (
            SELECT max(c.cycle) FROM decision.review_cycle c
            WHERE (c.tenant_id, c.recommendation_id) = (actor.tenant_id, act->>'recommendation_id'))
            AND NOT EXISTS (
                SELECT 1 FROM decision.decision_loop_event e
                WHERE (e.tenant_id, e.recommendation_id, e.review_cycle, e.event)
                    = (actor.tenant_id, act->>'recommendation_id', (act->>'cycle')::integer, 'close')));
END $$;
REVOKE ALL ON FUNCTION app.m09_open_follow_up(text, text, text, uuid, uuid, uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m09_open_follow_up(text, text, text, uuid, uuid, uuid) TO qisha_app;

-- NULL means that this action already has a follow-up for the indicator. p_stated holds
-- the versions that the request named: one that it left out matches any, so leaving it
-- out cannot open a second follow-up from another baseline. The guard of 041 derives
-- the versions from storage and proves the scope, the window and the open review cycle, which has not been closed.
CREATE FUNCTION app.m09_declare_follow_up(
    proof text, csrf text, p_action uuid, key uuid, p_digest text, p_run uuid, p_definitions jsonb,
    p_metric text, p_stated jsonb, p_start date, p_end date
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; act jsonb; made uuid := gen_random_uuid(); event_id text := gen_random_uuid()::text;
        happened timestamptz;
BEGIN
    act := decision.open_follow_up(proof, csrf, 'C', p_action);
    IF act IS NULL OR p_stated - ARRAY['instruments', 'skills', 'targets'] IS DISTINCT FROM '{}'::jsonb
       OR p_stated->>'instruments' IS NULL OR EXISTS (
            SELECT 1 FROM jsonb_each_text(p_stated) stated
            WHERE stated.value IS DISTINCT FROM p_definitions->stated.key->>'id') THEN
        RAISE EXCEPTION 'Follow-up unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF EXISTS (
        SELECT 1 FROM decision.follow_up f
        WHERE (f.tenant_id, f.action_id, f.metric_code) = (actor.tenant_id, p_action, p_metric)
          AND f.instrument_version = p_stated->>'instruments'
          AND (p_stated->>'skills' IS NULL OR f.skill_version = p_stated->>'skills')
          AND (p_stated->>'targets' IS NULL OR f.target_version = p_stated->>'targets')
    ) THEN
        RETURN NULL;
    END IF;
    happened := clock_timestamp();
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   resource_id, action, outcome, policy_version, reference)
    VALUES (actor.tenant_id, event_id, happened, 'followup.declared', actor.user_id::text, actor.active_role, 'R19',
            made::text, 'C', 'succeeded', 'qisha-access-matrix-1.0.0', p_action::text);
    INSERT INTO decision.follow_up_command (
        tenant_id, follow_up_id, actor_id, idempotency_key, request_sha256, recommendation_id, review_cycle,
        baseline_manifest_sha256, baseline_definitions, audit_event_id)
    SELECT actor.tenant_id, made, actor.user_id, key::text, p_digest, act->>'recommendation_id',
           (act->>'cycle')::integer, r.input_manifest_sha256, p_definitions, event_id
    FROM measure.calculation_run r WHERE (r.tenant_id, r.id) = (actor.tenant_id, p_run);
    INSERT INTO decision.follow_up (
        tenant_id, id, action_id, baseline_run_id, declared_by, declared_at, metric_code, instrument_version,
        skill_version, target_version, window_start, window_end)
    VALUES (actor.tenant_id, made, p_action, p_run, actor.user_id, happened, p_metric,
            p_definitions->'instruments'->>'id', p_definitions->'skills'->>'id', p_definitions->'targets'->>'id',
            p_start, p_end);
    RETURN decision.follow_up_state(actor.tenant_id, made);
END $$;
REVOKE ALL ON FUNCTION app.m09_declare_follow_up(text, text, uuid, uuid, text, uuid, jsonb, text, jsonb, date, date)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m09_declare_follow_up(text, text, uuid, uuid, text, uuid, jsonb, text, jsonb, date, date)
    TO qisha_app;

-- Exactly one of p_run and p_code is set. The guard of 041 derives the versions, the times
-- and the label from storage and refuses any other. The constraints refuse a code without
-- its catalogue binding.
CREATE FUNCTION app.m09_record_follow_up(
    proof text, csrf text, p_follow_up uuid, p_run uuid, p_code text, p_label text, p_catalogue text[],
    p_definitions jsonb, p_from timestamptz, p_to timestamptz
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; event_id text := gen_random_uuid()::text; happened timestamptz;
BEGIN
    IF decision.open_follow_up(proof, csrf, 'U', p_follow_up) IS NULL THEN
        RAISE EXCEPTION 'Follow-up unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    happened := clock_timestamp();
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   resource_id, action, outcome, reason_code, policy_version, reference, versions)
    VALUES (actor.tenant_id, event_id, happened, 'followup.recorded', actor.user_id::text, actor.active_role, 'R19',
            p_follow_up::text, 'U', 'succeeded', p_code, 'qisha-access-matrix-1.0.0', p_follow_up::text,
            CASE WHEN p_code IS NULL THEN '{}'::text[]
                 ELSE ARRAY[p_catalogue[1] || ':' || p_catalogue[2], p_catalogue[3], p_catalogue[5]] END);
    INSERT INTO decision.follow_up_outcome_command (
        tenant_id, follow_up_id, actor_id, audit_event_id, absence_reason_code, catalogue_id, catalogue_version,
        catalogue_decision, catalogue_baseline, catalogue_sha256, outcome_definitions, measured_from, measured_to)
    VALUES (actor.tenant_id, p_follow_up, actor.user_id, event_id, p_code, p_catalogue[1], p_catalogue[2],
            p_catalogue[3], p_catalogue[4], p_catalogue[5], p_definitions, p_from, p_to);
    INSERT INTO decision.follow_up_outcome (
        tenant_id, follow_up_id, outcome_run_id, absence_reason_code, label, recorded_by, recorded_at)
    VALUES (actor.tenant_id, p_follow_up, p_run, p_code, p_label, actor.user_id, happened);
    RETURN decision.follow_up_state(actor.tenant_id, p_follow_up);
END $$;
REVOKE ALL ON FUNCTION app.m09_record_follow_up(
    text, text, uuid, uuid, text, text, text[], jsonb, timestamptz, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m09_record_follow_up(
    text, text, uuid, uuid, text, text, text[], jsonb, timestamptz, timestamptz) TO qisha_app;
RESET ROLE;
