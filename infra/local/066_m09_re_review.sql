-- Controlled disposable profile: what a recomputed result does to drafts, reviews and follow-ups
-- (FR-021, FR-236, BR-072; W04-05 section 14.4 and 14.5). Requires 057, 058 and 062.
-- Nothing stored changes: measure.run_successor already keeps, append-only, which run replaced which,
-- when, and whether any exact metric differs. The states here follow from it.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- The run that a record made for p_run is linked to now: the last one of equal results.
CREATE FUNCTION measure.linked_run(t uuid, p_run uuid) RETURNS uuid
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH RECURSIVE link(id, depth) AS (
        SELECT p_run, 0
        UNION ALL
        SELECT s.successor_id, link.depth + 1 FROM link
        JOIN measure.run_successor s ON (s.tenant_id, s.run_id) = (t, link.id) AND NOT s.metrics_differ
    ) SELECT id FROM link ORDER BY depth DESC LIMIT 1
$$;
-- The runs that replaced p_run, whether or not the result differs, and p_run itself.
CREATE FUNCTION measure.run_line(t uuid, p_run uuid) RETURNS TABLE (id uuid, depth integer)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH RECURSIVE line(id, depth) AS (
        SELECT p_run, 0
        UNION ALL
        SELECT s.successor_id, line.depth + 1 FROM line
        JOIN measure.run_successor s ON (s.tenant_id, s.run_id) = (t, line.id)
    ) SELECT line.id, line.depth FROM line
$$;
-- The run that stands for p_run today, or NULL while its recomputation is outstanding.
CREATE FUNCTION measure.standing_run(t uuid, p_run uuid) RETURNS uuid
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT head.id FROM (SELECT line.id FROM measure.run_line(t, p_run) line ORDER BY line.depth DESC LIMIT 1) head
    WHERE NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id, e.run_id) = (t, head.id))
$$;
-- One row when the linked run is not current. A write also locks that run, as a stale marker does,
-- so that neither can miss the other; it already holds the lock on p_run.
CREATE FUNCTION measure.unsettled_run(t uuid, p_run uuid) RETURNS SETOF boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT true FROM measure.result_status_event e
    WHERE (e.tenant_id, e.run_id) = (t, measure.linked_run(t, p_run)) LIMIT 1
$$;
CREATE FUNCTION measure.lock_unsettled_run(t uuid, p_run uuid) RETURNS SETOF boolean
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE held uuid; linked uuid := measure.linked_run(t, p_run);
BEGIN
    WHILE linked IS DISTINCT FROM held LOOP
        held := linked;
        PERFORM 1 FROM measure.calculation_run r WHERE (r.tenant_id, r.id) = (t, held) FOR SHARE;
        linked := measure.linked_run(t, held);
    END LOOP;
    RETURN QUERY SELECT * FROM measure.unsettled_run(t, held);
END $$;

-- An equal result changes no state (W04-05 section 14.4), so the guards ask about the linked run.
-- Each function keeps the rest of its text: only this one condition is replaced, exactly once.
DO $$
DECLARE target record; body text; condition constant text :=
    'SELECT 1 FROM measure\.result_status_event (\w+)\s+WHERE \(\1\.tenant_id, \1\.run_id\) = \(([\w.]+), ([\w.]+)\)';
BEGIN
    FOR target IN SELECT * FROM (VALUES
            ('decision.guard_review_history_insert()', 'lock_unsettled_run'),
            ('decision.guard_review_publication()', 'lock_unsettled_run'),
            ('decision.reject_unbound_corrective_action()', 'lock_unsettled_run'),
            ('decision.open_loop(text,text,text,uuid)', 'lock_unsettled_run'),
            ('decision.draft_state(uuid,text)', 'unsettled_run')) made(name, check_function) LOOP
        body := pg_get_functiondef(target.name::regprocedure);
        IF regexp_count(body, condition) <> 1 THEN
            RAISE EXCEPTION 'Unexpected definition of %', target.name;
        END IF;
        EXECUTE regexp_replace(body, condition, format('SELECT 1 FROM measure.%I(\2, \3)', target.check_function));
    END LOOP;
    -- The report of a run also traces the drafts that are linked to it.
    body := pg_get_functiondef('decision.report_traces(text,uuid,uuid)'::regprocedure);
    IF regexp_count(body, '\(r\.tenant_id, r\.run_id\) = \(run\.tenant_id, run\.id\)') <> 1 THEN
        RAISE EXCEPTION 'Unexpected definition of decision.report_traces';
    END IF;
    EXECUTE regexp_replace(body, '\(r\.tenant_id, r\.run_id\) = \(run\.tenant_id, run\.id\)',
                           'r.tenant_id = run.tenant_id AND measure.linked_run(r.tenant_id, r.run_id) = run.id');
    body := pg_get_functiondef('decision.reported_run(uuid,uuid)'::regprocedure);
    IF regexp_count(body, 'SELECT r\.run_id FROM') <> 1 THEN
        RAISE EXCEPTION 'Unexpected definition of decision.reported_run';
    END IF;
    EXECUTE regexp_replace(body, 'SELECT r\.run_id FROM', 'SELECT measure.linked_run(t, r.run_id) FROM');
END $$;

-- The state of a draft, decided or not, whose result changed: 'needs_re_review', or 'superseded'
-- once its rule was evaluated again on a later run. The earlier review, action and loop events stay
-- as they are. NULL covers any other draft and one that was never released to readers.
-- 'superseded' tells only that the evaluation was requested, not what it found.
CREATE FUNCTION decision.re_review_state(t uuid, p_recommendation text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object(
        'program_id', run.program_id, 'cohort_id', run.cohort_id, 'group_id', run.group_id,
        'metric', rule.content->>'metric', 'cycle', 1, 'revision', 0, 'reviewer', NULL,
        'version', r.version + (SELECT count(*) FROM decision.recommendation_evidence e
                                WHERE (e.tenant_id, e.recommendation_id) = (t, r.id)),
        'status', CASE WHEN EXISTS (
            SELECT 1 FROM measure.run_line(t, changed.successor_id) line
            JOIN decision.recommendation later ON (later.tenant_id, later.run_id) = (t, line.id)
            JOIN decision.recommendation_rule_version again ON (again.tenant_id, again.id) = (t, later.rule_id)
            WHERE again.rule_code = rule.rule_code) THEN 'superseded' ELSE 'needs_re_review' END)
    FROM decision.recommendation r
    JOIN decision.recommendation_rule_version rule ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
    JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (r.tenant_id, r.run_id)
    JOIN measure.run_successor changed
      ON (changed.tenant_id, changed.run_id) = (t, measure.linked_run(t, r.run_id)) AND changed.metrics_differ
    WHERE (r.tenant_id, r.id) = (t, p_recommendation) AND r.state IN ('draft', 'pending_review')
      AND m11_private.metric_released(t, run.id, rule.content->>'metric')
$$;

-- How many drafts one page examines at most, so that a filter without matches stays bounded.
CREATE FUNCTION decision.draft_scan_limit() RETURNS integer
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$ SELECT 500 $$;

-- C-02, second step, with the re-review states. A state that no listed draft can have answers at
-- once, and the release is checked last. 'after' is the last draft examined when the bound stopped
-- the page: the next page continues there, even if this one is empty.
CREATE OR REPLACE FUNCTION app.m09_list_recommendations(
    proof text, p_scopes jsonb, p_state text, p_assigned boolean, p_after uuid, p_limit integer
) RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; refusal jsonb := decision.reader_refusal(proof); held jsonb; candidate record; state jsonb;
        data jsonb := '[]'; examined integer := 0; last uuid;
BEGIN
    IF refusal IS NOT NULL THEN
        RETURN refusal;
    ELSIF p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 201 THEN
        RAISE EXCEPTION 'Recommendations unavailable' USING ERRCODE = '42501';
    ELSIF p_state NOT IN ('draft', 'pending_review', 'pending_reviewer', 'needs_re_review', 'superseded') THEN
        RETURN jsonb_build_object('data', data);
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT coalesce(jsonb_agg(again.scope), '[]'::jsonb) INTO held FROM (
        SELECT decision.draft_scope(proof, (scope.value->>'program_id')::uuid, (scope.value->>'cohort_id')::uuid,
                                    (scope.value->>'group_id')::uuid) AS scope
        FROM jsonb_array_elements(p_scopes) scope) again
    WHERE again.scope IS NOT NULL;
    FOR candidate IN
        SELECT page.draft, page.assigned_only, coalesce(latest.status, (page.draft).state) AS status,
               CASE WHEN latest.status = 'pending_review' THEN latest.reviewer_id END AS reviewer
        FROM (
            SELECT r AS draft, h.assigned_only FROM decision.recommendation r
            JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (r.tenant_id, r.run_id)
            JOIN jsonb_to_recordset(held) h(program_id uuid, cohort_id uuid, group_id uuid, assigned_only boolean)
              ON (h.program_id, h.cohort_id, h.group_id) = (run.program_id, run.cohort_id, run.group_id)
            WHERE r.tenant_id = actor.tenant_id AND r.state IN ('draft', 'pending_review')
              AND (p_after IS NULL OR r.id::uuid > p_after)
            ORDER BY r.id::uuid LIMIT decision.draft_scan_limit()) page
        LEFT JOIN LATERAL (
            SELECT c.status, c.reviewer_id FROM decision.review_coordination_command c
            WHERE (c.tenant_id, c.recommendation_id) = ((page.draft).tenant_id, (page.draft).id)
            ORDER BY c.cycle DESC, c.revision DESC LIMIT 1) latest ON true
        ORDER BY (page.draft).id::uuid
    LOOP
        examined := examined + 1; last := (candidate.draft).id::uuid; state := NULL;
        IF p_state IS NULL OR p_state = candidate.status OR candidate.status IN ('pending_review', 'pending_reviewer') THEN
            CONTINUE WHEN (coalesce(p_assigned, false) OR candidate.assigned_only)
                AND candidate.reviewer IS DISTINCT FROM actor.user_id;
            state := decision.draft_state(actor.tenant_id, (candidate.draft).id);
        END IF;
        IF state IS NULL AND NOT coalesce(p_assigned, false) AND NOT candidate.assigned_only
           AND (p_state IS NULL OR p_state IN ('needs_re_review', 'superseded')) THEN
            state := decision.re_review_state(actor.tenant_id, (candidate.draft).id);
        END IF;
        CONTINUE WHEN state IS NULL OR p_state IS NOT NULL AND state->>'status' <> p_state
            OR (coalesce(p_assigned, false) OR candidate.assigned_only)
               AND (state->>'reviewer')::uuid IS DISTINCT FROM actor.user_id;
        data := data || decision.draft_view(candidate.draft, state);
        EXIT WHEN jsonb_array_length(data) >= p_limit;
    END LOOP;
    RETURN jsonb_build_object('data', data, 'after',
        CASE WHEN jsonb_array_length(data) < p_limit AND examined = decision.draft_scan_limit() THEN last END);
END $$;

-- C-03. A draft that needs a new review shows its state, without the withdrawn figures and text.
ALTER FUNCTION app.m09_read_recommendation(text, uuid) RENAME TO m09_read_undecided;
CREATE FUNCTION app.m09_read_recommendation(proof text, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; answer jsonb := app.m09_read_undecided(proof, p_id); r decision.recommendation; state jsonb;
        scope jsonb;
BEGIN
    IF answer#>>'{refused,code}' IS DISTINCT FROM 'not_found' THEN
        RETURN answer;
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    SELECT * INTO r FROM decision.recommendation d
    WHERE (d.tenant_id, d.id) = (actor.tenant_id, replace(p_id::text, '-', ''));
    state := decision.re_review_state(r.tenant_id, r.id);
    IF state IS NOT NULL THEN
        scope := decision.draft_scope(proof, (state->>'program_id')::uuid, (state->>'cohort_id')::uuid,
                                      (state->>'group_id')::uuid);
    END IF;
    IF scope IS NULL OR (scope->>'assigned_only')::boolean THEN
        RETURN answer;
    END IF;
    RETURN scope || jsonb_build_object('tenant_id', r.tenant_id, 'status', state->>'status',
        'etag', format('"%s"', state->>'version'), 'body', decision.draft_view(r, state));
END $$;

-- W04-05 section 14.5: a follow-up is compared with the run that stands for its baseline today.
DO $$
DECLARE body text;
BEGIN
    body := pg_get_functiondef('decision.follow_up_state(uuid,uuid)'::regprocedure);
    IF regexp_count(body, 'measure\.follow_up_evidence\(f\.tenant_id, f\.baseline_run_id\)') <> 1
       OR regexp_count(body, '''comparable'',') <> 1 THEN
        RAISE EXCEPTION 'Unexpected definition of decision.follow_up_state';
    END IF;
    body := replace(body, 'measure.follow_up_evidence(f.tenant_id, f.baseline_run_id)',
                    'measure.follow_up_evidence(f.tenant_id, measure.standing_run(f.tenant_id, f.baseline_run_id))');
    EXECUTE replace(body, '''comparable'',',
                    '''standing_baseline'', measure.standing_run(f.tenant_id, f.baseline_run_id), ''comparable'',');
    body := pg_get_functiondef('decision.reject_unbound_follow_up()'::regprocedure);
    IF regexp_count(body, 'measure\.follow_up_evidence\(declared\.tenant_id, declared\.baseline_run_id\) base') <> 1
       OR regexp_count(body, 'NEW\.outcome_run_id <> declared\.baseline_run_id') <> 1 THEN
        RAISE EXCEPTION 'Unexpected definition of decision.reject_unbound_follow_up';
    END IF;
    body := replace(body, 'measure.follow_up_evidence(declared.tenant_id, declared.baseline_run_id) base',
        'measure.follow_up_evidence(declared.tenant_id, measure.standing_run(declared.tenant_id, declared.baseline_run_id)) base');
    EXECUTE replace(body, 'NEW.outcome_run_id <> declared.baseline_run_id',
        'NOT EXISTS (SELECT 1 FROM measure.run_line(declared.tenant_id, declared.baseline_run_id) line WHERE line.id = NEW.outcome_run_id)');
END $$;

-- Whether a recorded descriptive outcome still describes a measurement: both runs, as they stand
-- today, hold the value; the measurement lies in the declared window; and none of it is dated later
-- than the moment it was recorded, which the database clock gave.
CREATE FUNCTION decision.outcome_holds(t uuid, p_follow_up uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT coalesce((
        SELECT measure.result_has(base.result, f.metric_code) AND measure.result_has(made.result, f.metric_code)
               AND (made.measured_from AT TIME ZONE 'UTC')::date >= f.window_start
               AND (made.measured_to AT TIME ZONE 'UTC')::date <= f.window_end
               AND made.measured_to <= o.recorded_at
        FROM decision.follow_up_outcome o
        JOIN decision.follow_up f ON (f.tenant_id, f.id) = (o.tenant_id, o.follow_up_id)
        CROSS JOIN LATERAL measure.follow_up_evidence(t, measure.standing_run(t, f.baseline_run_id)) base
        CROSS JOIN LATERAL measure.follow_up_evidence(t, measure.standing_run(t, o.outcome_run_id)) made
        WHERE (o.tenant_id, o.follow_up_id, o.label) = (t, p_follow_up, 'descriptive')), false)
$$;
DO $$
DECLARE body text := pg_get_functiondef('decision.loop_reason_holds(jsonb,text,text)'::regprocedure);
BEGIN
    IF regexp_count(body, 'o\.label = ''descriptive'' OR') <> 1 THEN
        RAISE EXCEPTION 'Unexpected definition of decision.loop_reason_holds';
    END IF;
    EXECUTE replace(body, 'o.label = ''descriptive'' OR', 'decision.outcome_holds(f.tenant_id, f.id) OR');
END $$;

REVOKE ALL ON FUNCTION measure.linked_run(uuid, uuid), measure.run_line(uuid, uuid), measure.standing_run(uuid, uuid),
    measure.unsettled_run(uuid, uuid), measure.lock_unsettled_run(uuid, uuid), decision.re_review_state(uuid, text),
    decision.draft_scan_limit(), decision.outcome_holds(uuid, uuid), app.m09_read_undecided(text, uuid),
    app.m09_read_recommendation(text, uuid) FROM PUBLIC, qisha_app;
GRANT EXECUTE ON FUNCTION app.m09_read_recommendation(text, uuid) TO qisha_app;
RESET ROLE;
