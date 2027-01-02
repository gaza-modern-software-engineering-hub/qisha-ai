-- PR51: a trainee's appeal on an item of their own Passport (API-PP-05 to API-PP-10; FR-035, FR-036,
-- FR-234 to FR-236; W04-04 section 9) and corrected assessor scores as successors (PR50 amendment).
-- Disposable profile only. Requires 050, 053, 057, 059, 064 and 065.
--
-- An appeal changes no evidence. Accepting one about measured evidence needs an approved correction
-- made after the appeal; that approval already marked the runs stale and queued their recomputation.
-- Accepting one about a competency decision flags that decision for re-review and leaves it as it is.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- Approved reason codes. No catalogue is approved for appeals yet, so the table starts empty and
-- every write stays unavailable until an approval is recorded.
CREATE TABLE passport.appeal_reason_code (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    operation text NOT NULL CHECK (operation IN ('API-PP-05', 'API-PP-09', 'API-PP-10')),
    outcome text NOT NULL CHECK ((operation, outcome) IN (
        ('API-PP-05', 'submitted'), ('API-PP-09', 'accepted'), ('API-PP-09', 'rejected'), ('API-PP-10', 'escalated'))),
    code text NOT NULL CHECK (code ~ '^[A-Za-z][A-Za-z0-9_-]{0,63}$'),
    catalogue_id text NOT NULL CHECK (length(btrim(catalogue_id)) > 0),
    catalogue_version text NOT NULL CHECK (length(btrim(catalogue_version)) > 0),
    approval_ref text NOT NULL CHECK (length(btrim(approval_ref)) > 0),
    PRIMARY KEY (tenant_id, outcome, code)
);

CREATE TABLE passport.correction_appeal (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    skill_id uuid NOT NULL,
    dimension text NOT NULL,
    source_ref uuid,
    batch_id uuid,
    -- The decision that the appeal is about, and who took it.
    decision_id uuid,
    original_decided_by uuid,
    reason_code text NOT NULL,
    reason_note text CHECK (length(reason_note) <= 500),
    submitted_by uuid NOT NULL,
    submitted_at timestamptz NOT NULL,
    key_digest bytea NOT NULL,
    request_digest bytea NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, submitted_by, key_digest),
    CHECK ((decision_id IS NULL) = (original_decided_by IS NULL)),
    FOREIGN KEY (tenant_id, program_id, trainee_id) REFERENCES core.trainee_in_program (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, skill_id) REFERENCES defs.skill_version (tenant_id, id),
    FOREIGN KEY (tenant_id, decision_id) REFERENCES competency.decision (tenant_id, id),
    FOREIGN KEY (tenant_id, submitted_by) REFERENCES core.user_account (tenant_id, id)
);
CREATE INDEX correction_appeal_scope_idx ON passport.correction_appeal
    (tenant_id, program_id, cohort_id, group_id, id);

-- The status history. The last event is the current state and its number is the version.
CREATE TABLE passport.appeal_event (
    tenant_id uuid NOT NULL,
    appeal_id uuid NOT NULL,
    version integer NOT NULL CHECK (version >= 1),
    state text NOT NULL CHECK (state IN ('submitted', 'pending_reviewer', 'escalated', 'accepted', 'rejected')),
    -- NULL for the routing step, which the system takes.
    actor_id uuid,
    actor_role text,
    original_decided_by uuid,
    reason_code text,
    reason_note text CHECK (length(reason_note) <= 1000),
    correction_id uuid,
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, appeal_id, version),
    CHECK ((actor_id IS NULL) = (state = 'pending_reviewer') AND (actor_id IS NULL) = (actor_role IS NULL)),
    CHECK (state NOT IN ('accepted', 'rejected') OR original_decided_by IS NULL OR actor_id <> original_decided_by),
    CHECK (state NOT IN ('accepted', 'rejected', 'escalated') OR reason_code IS NOT NULL),
    FOREIGN KEY (tenant_id, appeal_id) REFERENCES passport.correction_appeal (tenant_id, id),
    FOREIGN KEY (tenant_id, correction_id) REFERENCES "import".correction (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id)
);
CREATE UNIQUE INDEX one_appeal_outcome ON passport.appeal_event (tenant_id, appeal_id)
    WHERE state IN ('accepted', 'rejected');

-- A corrected assessor score. The original row and every decision keep their bytes.
CREATE TABLE competency.score_successor (
    tenant_id uuid NOT NULL,
    score_id uuid NOT NULL,
    revision integer NOT NULL CHECK (revision >= 1),
    value text NOT NULL,
    appeal_id uuid NOT NULL,
    handled_by uuid NOT NULL,
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, score_id, revision),
    FOREIGN KEY (tenant_id, score_id) REFERENCES competency.assessor_score (tenant_id, id),
    FOREIGN KEY (tenant_id, appeal_id) REFERENCES passport.correction_appeal (tenant_id, id),
    FOREIGN KEY (tenant_id, handled_by) REFERENCES core.user_account (tenant_id, id)
);

DO $$
DECLARE made regclass;
BEGIN
    FOREACH made IN ARRAY ARRAY['passport.appeal_reason_code', 'passport.correction_appeal', 'passport.appeal_event',
                                'competency.score_successor']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', made);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', made);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())', made);
        EXECUTE format('CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON %s
            FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change()', made);
        EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %s
            FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate()', made);
        EXECUTE format('REVOKE ALL ON %s FROM PUBLIC, qisha_app, qisha_worker', made);
    END LOOP;
END $$;

CREATE FUNCTION passport.appeal_audit(t uuid, p_actor uuid, p_role text, p_event text, p_appeal uuid, p_action text,
                                      p_outcome text, p_reason text, p_coi text DEFAULT NULL) RETURNS void
LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role, resource_type,
                                   resource_id, action, outcome, reason_code, policy_version, coi_result)
    VALUES (t, gen_random_uuid()::text, clock_timestamp(),
            CASE WHEN p_outcome IN ('denied', 'permitted') THEN 'access.decision' ELSE p_event END, p_actor::text,
            p_role, 'R21', p_appeal::text, p_action, p_outcome, p_reason, 'qisha-access-matrix-1.0.0', p_coi)
$$;

-- p_reason is the audited cause; the caller learns only p_code.
CREATE FUNCTION passport.appeal_refused(actor jsonb, p_event text, p_code text, p_reason text DEFAULT NULL,
                                        p_appeal uuid DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF actor IS NOT NULL THEN
        PERFORM passport.appeal_audit((actor->>'tenant_id')::uuid, (actor->>'user_id')::uuid, actor->>'active_role',
                                      p_event, p_appeal, p_event, 'denied', coalesce(p_reason, p_code));
    END IF;
    RETURN jsonb_build_object('refusal', p_code);
END $$;

CREATE FUNCTION passport.appeal_reason(t uuid, p_operation text, p_outcome text, p_code text) RETURNS text
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN count(*) = 0 THEN 'unavailable'
                WHEN coalesce(bool_or((r.outcome, r.code) = (p_outcome, p_code)), false) THEN NULL
                ELSE 'validation_failed' END
    FROM passport.appeal_reason_code r WHERE (r.tenant_id, r.operation) = (t, p_operation)
$$;

-- The trainee bound to this session, as app.m10_own_passport decides it, or no row.
CREATE FUNCTION passport.appeal_account(actor jsonb) RETURNS SETOF core.trainee_account
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT a.* FROM core.trainee_account a
    WHERE a.tenant_id = (actor->>'tenant_id')::uuid AND a.user_id = (actor->>'user_id')::uuid AND EXISTS (
        SELECT 1 FROM core.session_role_binding b JOIN gov.role_assignment r
          ON (r.tenant_id, r.id, r.user_id) = (b.tenant_id, b.role_assignment_id, b.user_id)
        WHERE (b.tenant_id, b.session_id) = (a.tenant_id, (actor->>'session_id')::uuid)
          AND r.role = 'Trainee' AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
          AND (r.program_id IS NULL OR r.program_id = a.program_id))
$$;

-- An individual read needs the grant of the role: QUALITY for the M&E officer (W04-04 section 9),
-- REVIEW_DECISION for the Expert, as for API-PP-04. A Training Manager sees the status only.
CREATE FUNCTION passport.appeal_grant(t uuid, p_user uuid, p_role text, p_program uuid, p_cohort uuid, p_group uuid)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT p_role = 'TrainingManager' OR EXISTS (SELECT 1 FROM gov.scoped_grant g
        JOIN audit.governance_authority_event e ON (e.tenant_id, e.authority_id, e.id, e.actor_id, e.event_type)
          = (g.tenant_id, g.id, g.audit_ref, g.approved_by, 'grant.approved')
        WHERE (g.tenant_id, g.subject_user_id, g.grantee_role, g.program_id) = (t, p_user, p_role, p_program)
          AND (p_role, g.grant_type, g.purpose_code) IN (
              ('MEOfficer', 'individual_quality', 'QUALITY_ASSURANCE'),
              ('ExpertApprover', 'approval_review', 'REVIEW_DECISION'))
          AND (g.cohort_id IS NULL OR g.cohort_id = p_cohort) AND (g.group_id IS NULL OR g.group_id = p_group)
          AND g.revoked_at IS NULL AND g.validity @> clock_timestamp())
$$;

CREATE FUNCTION passport.appeal_duty(actor jsonb, p_program uuid, p_cohort uuid, p_group uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT coalesce(competency.holds_duty((actor->>'tenant_id')::uuid, (actor->>'user_id')::uuid, p_program, p_cohort,
            p_group, CASE actor->>'active_role' WHEN 'MEOfficer' THEN 'me' WHEN 'ExpertApprover' THEN 'reviewer'
                                                WHEN 'TrainingManager' THEN 'manager' END), false)
       AND EXISTS (SELECT 1 FROM int001_private.session_scope((actor->>'tenant_id')::uuid,
            (actor->>'session_id')::uuid, p_program, p_cohort, p_group))
       AND passport.appeal_grant((actor->>'tenant_id')::uuid, (actor->>'user_id')::uuid, actor->>'active_role',
            p_program, p_cohort, p_group)
$$;

-- Everyone who made the evidence or a decision that the appeal is about (SOD-05, SOD-06): trainers,
-- assessors, the deciders of the competency, who imported the trainee's results for this skill, and
-- who asked for or decided a correction of them before p_before. A later one answers the appeal.
CREATE FUNCTION passport.appeal_parties(t uuid, p_program uuid, p_trainee uuid, p_skill uuid, p_before timestamptz)
RETURNS uuid[] LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE parties uuid[] := competency.correction_parties(t, p_program, p_trainee, p_skill);
BEGIN
    INSERT INTO competency.read_context VALUES (pg_backend_pid(), txid_current(), t) ON CONFLICT DO NOTHING;
    parties := parties || ARRAY(
        SELECT d.decided_by FROM competency.decision d
        WHERE (d.tenant_id, d.program_id, d.trainee_id) = (t, p_program, p_trainee)
          AND competency.same_skill(t, d.skill_id, p_skill)
        UNION SELECT who.id FROM "import".import_batch b CROSS JOIN LATERAL unnest(ARRAY[b.creator, b.requested_by]) who(id)
        WHERE (b.tenant_id, b.program_id, b.state) = (t, p_program, 'committed')
          AND competency.same_skill(t, p_skill, CASE WHEN pg_input_is_valid(b.destination#>>'{versions,skills,id}', 'uuid')
                                                     THEN (b.destination#>>'{versions,skills,id}')::uuid END)
          AND EXISTS (SELECT 1 FROM core.roster_membership m WHERE (m.tenant_id, m.program_id, m.trainee_id)
                      = (t, p_program, p_trainee) AND m.roster_id::text = b.destination#>>'{scope,roster_version_id}')
        UNION SELECT who.id FROM "import".correction c
        LEFT JOIN "import".correction_decision d ON (d.tenant_id, d.correction_id) = (c.tenant_id, c.id)
             AND d.decided_at <= p_before
        CROSS JOIN LATERAL (VALUES (c.requested_by), (coalesce(d.decided_by, c.requested_by))) who(id)
        WHERE (c.tenant_id, c.program_id, c.trainee_id) = (t, p_program, p_trainee) AND c.requested_at <= p_before
          AND competency.same_skill(t, p_skill, c.skill_version_id));
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    RETURN parties;
END $$;

-- Whether anyone can handle the appeal now: an assigned M&E officer with a QUALITY grant who is
-- provably none of the parties.
CREATE FUNCTION passport.appeal_handler_exists(a passport.correction_appeal) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    WITH involved AS MATERIALIZED (
        SELECT passport.appeal_parties(a.tenant_id, a.program_id, a.trainee_id, a.skill_id, a.submitted_at) AS parties)
    SELECT EXISTS (SELECT 1 FROM involved, core.staff_assignment s
        JOIN core.user_account u ON (u.tenant_id, u.id) = (s.tenant_id, s.user_id) AND u.active
        WHERE (s.tenant_id, s.program_id, s.cohort_id, s.duty) = (a.tenant_id, a.program_id, a.cohort_id, 'me')
          AND (s.group_id IS NULL OR s.group_id = a.group_id)
          AND s.revoked_at IS NULL AND s.validity @> clock_timestamp()
          AND EXISTS (SELECT 1 FROM gov.role_assignment r
              WHERE (r.tenant_id, r.user_id, r.role) = (s.tenant_id, s.user_id, 'MEOfficer')
                AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
                AND (r.program_id IS NULL OR r.program_id = a.program_id)
                AND (r.cohort_id IS NULL OR r.cohort_id = a.cohort_id)
                AND (r.group_id IS NULL OR r.group_id = a.group_id))
          AND passport.appeal_grant(a.tenant_id, s.user_id, 'MEOfficer', a.program_id, a.cohort_id, a.group_id)
          AND decision.independence(a.tenant_id, s.user_id, involved.parties) = 'clear')
$$;

-- Dimension 6, or evidence behind a competency decision, belongs to an Expert (FR-234).
CREATE FUNCTION passport.appeal_impact(a passport.correction_appeal) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT a.dimension = 'reviewed_practical_competency'
        OR competency.correction_impact(a.tenant_id, a.program_id, a.trainee_id, a.skill_id)
$$;

-- p_audience: 'own' for the trainee, 'staff' for a handler, 'summary' for a Training Manager. Nobody
-- receives an identity of staff (PDG-07). The trainee sees the code of the outcome without its note,
-- because no reference says that the note is for them.
CREATE FUNCTION passport.appeal_view(a passport.correction_appeal, p_audience text) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('id', a.id, 'state', head.state, 'version', head.version,
        'handler_role', CASE head.state WHEN 'submitted' THEN 'MEOfficer' WHEN 'escalated' THEN 'ExpertApprover'
                                        WHEN 'pending_reviewer' THEN NULL ELSE head.actor_role END,
        'evidence_item_ref', jsonb_build_object('dimension', a.dimension)
            || CASE WHEN p_audience = 'summary' THEN '{}' ELSE jsonb_strip_nulls(jsonb_build_object(
                   'skill_version_id', a.skill_id, 'source_ref', a.source_ref)) END,
        'history', (SELECT jsonb_agg(jsonb_strip_nulls(jsonb_build_object('state', e.state, 'actor_role', e.actor_role,
                        'at', to_char(e.recorded_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')))
                        ORDER BY e.version)
                    FROM passport.appeal_event e WHERE (e.tenant_id, e.appeal_id) = (a.tenant_id, a.id)))
        || CASE WHEN p_audience = 'summary' THEN '{}' ELSE jsonb_build_object('reason',
               jsonb_strip_nulls(jsonb_build_object('code', a.reason_code, 'note', a.reason_note))) END
        || CASE WHEN p_audience <> 'summary' AND head.state IN ('accepted', 'rejected') THEN
               jsonb_build_object('decision_reason', jsonb_strip_nulls(jsonb_build_object('code', head.reason_code,
                   'note', CASE WHEN p_audience = 'staff' THEN head.reason_note END))) ELSE '{}' END
        || CASE WHEN p_audience = 'staff' THEN jsonb_build_object('trainee_pseudo_id', (
               SELECT p.pseudo_id FROM core.trainee_in_program p
               WHERE (p.tenant_id, p.program_id, p.id) = (a.tenant_id, a.program_id, a.trainee_id))) ELSE '{}' END
    FROM (SELECT e.* FROM passport.appeal_event e WHERE (e.tenant_id, e.appeal_id) = (a.tenant_id, a.id)
          ORDER BY e.version DESC LIMIT 1) head
$$;

-- API-PP-05. The item must be a row of the Passport that the caller reads now; its scope, source and
-- original decider come from the stored records, never from the request.
CREATE FUNCTION app.m10_submit_appeal(proof text, csrf text, key text, p_skill uuid, p_dimension text, p_source text,
                                      p_code text, p_note text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; who jsonb; own core.trainee_account; prior passport.correction_appeal; made passport.correction_appeal;
        record_now jsonb; item record; place record; judged record; refusal text; digest bytea;
        event constant text := 'appeal.submitted';
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Appeal unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN passport.appeal_refused(NULL, event, 'unauthenticated');
    END IF;
    who := to_jsonb(actor);
    IF app.int001_csrf_valid(proof, csrf) IS DISTINCT FROM true THEN
        RETURN passport.appeal_refused(who, event, 'csrf_rejected');
    ELSIF actor.active_role <> 'Trainee' THEN
        RETURN passport.appeal_refused(who, event, 'forbidden', 'no_rule');
    ELSIF coalesce(length(key), 0) NOT BETWEEN 1 AND 128 THEN
        RETURN passport.appeal_refused(who, event, 'validation_failed');
    END IF;
    SELECT * INTO own FROM passport.appeal_account(who);
    IF NOT FOUND THEN
        RETURN passport.appeal_refused(who, event, 'forbidden', 'scope_denied');
    END IF;
    digest := sha256(convert_to(jsonb_build_array(p_skill, p_dimension, p_source, p_code, p_note)::text, 'UTF8'));
    PERFORM pg_advisory_xact_lock(hashtextextended(format('%s:%s:API-PP-05:%s', actor.tenant_id, actor.user_id, key), 68));
    SELECT * INTO prior FROM passport.correction_appeal a
    WHERE (a.tenant_id, a.submitted_by, a.key_digest) = (actor.tenant_id, actor.user_id, sha256(convert_to(key, 'UTF8')));
    IF FOUND THEN
        IF prior.request_digest <> digest THEN
            RETURN passport.appeal_refused(who, event, 'idempotency_key_reused', NULL, prior.id);
        END IF;
        RETURN jsonb_build_object('resource', passport.appeal_view(prior, 'own'), 'replayed', true);
    END IF;
    record_now := app.m10_own_passport(proof);
    IF record_now ? 'code' THEN
        RETURN passport.appeal_refused(who, event, record_now->>'code');
    END IF;
    SELECT count(*) AS found, min(skill->>'skill_version_id')::uuid AS skill_id, min(row_now->>'source_ref')::uuid AS source_ref
    INTO item FROM jsonb_array_elements(record_now->'skills') skill
    CROSS JOIN LATERAL jsonb_array_elements(skill->'dimensions') row_now
    WHERE row_now->>'dimension' = p_dimension AND (p_skill IS NULL OR skill->>'skill_version_id' = p_skill::text)
      AND (p_source IS NULL OR row_now->>'source_ref' = p_source);
    IF item.found = 0 THEN
        RETURN passport.appeal_refused(who, event, 'not_found', 'not_an_own_item');
    ELSIF item.found > 1 THEN
        RETURN passport.appeal_refused(who, event, 'validation_failed', 'ambiguous_item');
    END IF;
    refusal := passport.appeal_reason(actor.tenant_id, 'API-PP-05', 'submitted', p_code);
    IF refusal IS NOT NULL OR length(p_note) > 500 THEN
        RETURN passport.appeal_refused(who, event, coalesce(refusal, 'validation_failed'), 'reason_catalogue');
    END IF;
    -- Before the identity records of the possible handlers are read, as in every other decision.
    PERFORM 1 FROM int001_private.authority_fence f WHERE f.tenant_id = actor.tenant_id FOR SHARE;
    IF p_dimension = 'reviewed_practical_competency' THEN
        SELECT d.id, d.decided_by, d.cohort_id, d.membership_id INTO judged FROM competency.decision d
        WHERE (d.tenant_id, d.id, d.trainee_id) = (actor.tenant_id, item.source_ref, own.trainee_in_program_id);
    ELSE
        SELECT NULL::uuid AS id, NULL::uuid AS decided_by, NULL::uuid AS cohort_id, NULL::uuid AS membership_id INTO judged;
    END IF;
    -- The group of the source, or of the trainee's last frozen roster when the row names no source.
    INSERT INTO competency.read_context VALUES (pg_backend_pid(), txid_current(), actor.tenant_id) ON CONFLICT DO NOTHING;
    SELECT r.cohort_id, r.group_id, run.batch_id INTO place FROM core.roster_membership m
    JOIN core.roster_version r ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
    LEFT JOIN measure.calculation_run run ON (run.tenant_id, run.program_id, run.roster_version_id)
         = (r.tenant_id, r.program_id, r.id) AND run.id = item.source_ref
    WHERE (m.tenant_id, m.program_id, m.trainee_id) = (own.tenant_id, own.program_id, own.trainee_in_program_id)
      AND r.frozen_at IS NOT NULL
    ORDER BY (run.id IS NOT NULL OR m.id = judged.membership_id) IS TRUE DESC,
             (r.cohort_id = judged.cohort_id) IS TRUE DESC, r.frozen_at DESC, r.id LIMIT 1;
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    IF place.group_id IS NULL THEN
        RETURN passport.appeal_refused(who, event, 'not_found', 'no_frozen_roster');
    END IF;
    INSERT INTO passport.correction_appeal (tenant_id, program_id, cohort_id, group_id, trainee_id, skill_id, dimension,
        source_ref, batch_id, decision_id, original_decided_by, reason_code, reason_note, submitted_by, submitted_at,
        key_digest, request_digest)
    VALUES (own.tenant_id, own.program_id, place.cohort_id, place.group_id, own.trainee_in_program_id, item.skill_id,
        p_dimension, item.source_ref, place.batch_id, judged.id, judged.decided_by, p_code, p_note, actor.user_id,
        clock_timestamp(), sha256(convert_to(key, 'UTF8')), digest)
    RETURNING * INTO made;
    INSERT INTO passport.appeal_event (tenant_id, appeal_id, version, state, actor_id, actor_role, reason_code, recorded_at)
    VALUES (made.tenant_id, made.id, 1, 'submitted', actor.user_id, actor.active_role, p_code, made.submitted_at);
    IF NOT passport.appeal_handler_exists(made) THEN
        INSERT INTO passport.appeal_event (tenant_id, appeal_id, version, state, recorded_at)
        VALUES (made.tenant_id, made.id, 2, 'pending_reviewer', clock_timestamp());
    END IF;
    PERFORM passport.appeal_audit(actor.tenant_id, actor.user_id, actor.active_role, event, made.id, event,
                                  'succeeded', p_code);
    RETURN jsonb_build_object('resource', passport.appeal_view(made, 'own'), 'replayed', false);
END $$;

-- API-PP-09 (accept, reject) and API-PP-10 (escalate).
CREATE FUNCTION app.m10_decide_appeal(proof text, csrf text, p_id uuid, p_version integer, p_state text, p_code text,
                                      p_note text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; who jsonb; a passport.correction_appeal; head passport.appeal_event; standing text; refusal text;
        impact boolean; correction uuid; escalating boolean := p_state = 'escalated';
        event text := CASE WHEN p_state = 'escalated' THEN 'appeal.escalated' ELSE 'appeal.decided' END;
BEGIN
    IF session_user <> 'qisha_app' OR p_state IS NULL OR p_state NOT IN ('accepted', 'rejected', 'escalated') THEN
        RAISE EXCEPTION 'Appeal unavailable' USING ERRCODE = '42501';
    ELSIF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Appeals require read committed isolation' USING ERRCODE = '25000';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN passport.appeal_refused(NULL, event, 'unauthenticated');
    END IF;
    who := to_jsonb(actor);
    IF app.int001_csrf_valid(proof, csrf) IS DISTINCT FROM true THEN
        RETURN passport.appeal_refused(who, event, 'csrf_rejected', NULL, p_id);
    ELSIF NOT (actor.active_role = 'MEOfficer' OR NOT escalating AND actor.active_role = 'ExpertApprover') THEN
        RETURN passport.appeal_refused(who, event, 'forbidden', 'no_rule', p_id);
    END IF;
    -- Two decisions on one appeal, then the identity, duty and grant records of everyone involved.
    PERFORM pg_advisory_xact_lock(hashtextextended(p_id::text, 69));
    PERFORM 1 FROM int001_private.authority_fence f WHERE f.tenant_id = actor.tenant_id FOR SHARE;
    SELECT * INTO a FROM passport.correction_appeal x WHERE (x.tenant_id, x.id) = (actor.tenant_id, p_id);
    IF FOUND THEN
        SELECT * INTO head FROM passport.appeal_event e WHERE (e.tenant_id, e.appeal_id) = (a.tenant_id, a.id)
        ORDER BY e.version DESC LIMIT 1;
    END IF;
    -- An Expert knows only of what was escalated.
    IF a.id IS NULL OR NOT passport.appeal_duty(who, a.program_id, a.cohort_id, a.group_id)
       OR actor.active_role = 'ExpertApprover' AND NOT EXISTS (SELECT 1 FROM passport.appeal_event e
            WHERE (e.tenant_id, e.appeal_id, e.state) = (a.tenant_id, a.id, 'escalated')) THEN
        RETURN passport.appeal_refused(who, event, 'not_found', 'scope_denied', p_id);
    ELSIF NOT escalating AND actor.fresh_step_up IS NOT TRUE THEN
        RETURN passport.appeal_refused(who, event, 'reauth_required', NULL, p_id);
    END IF;
    IF NOT escalating THEN
        -- Someone who took part may escalate, since that is how the appeal reaches an independent person.
        standing := CASE WHEN a.submitted_by = actor.user_id THEN 'conflict' ELSE decision.independence(
            a.tenant_id, actor.user_id,
            passport.appeal_parties(a.tenant_id, a.program_id, a.trainee_id, a.skill_id, a.submitted_at)) END;
        IF standing <> 'clear' THEN
            RETURN passport.appeal_refused(who, event,
                CASE standing WHEN 'conflict' THEN 'separation_of_duties' ELSE 'forbidden' END,
                CASE standing WHEN 'conflict' THEN 'separation_of_duties' ELSE 'identity_unverified' END, p_id);
        END IF;
    END IF;
    IF p_version IS NULL THEN
        RETURN passport.appeal_refused(who, event, 'precondition_required', NULL, p_id);
    ELSIF p_version <> head.version THEN
        RETURN passport.appeal_refused(who, event, 'precondition_failed', NULL, p_id);
    ELSIF head.state IN ('accepted', 'rejected') OR escalating AND head.state = 'escalated' THEN
        RETURN passport.appeal_refused(who, event, 'state_conflict', NULL, p_id);
    END IF;
    impact := passport.appeal_impact(a);
    IF NOT escalating AND actor.active_role = 'MEOfficer' AND (impact OR head.state = 'escalated') THEN
        RETURN passport.appeal_refused(who, event, 'escalation_required',
            CASE WHEN impact THEN 'competency_impact' ELSE 'escalated' END, p_id);
    END IF;
    refusal := passport.appeal_reason(actor.tenant_id, CASE WHEN escalating THEN 'API-PP-10' ELSE 'API-PP-09' END,
                                      p_state, p_code);
    IF refusal IS NOT NULL OR length(p_note) > 1000 THEN
        RETURN passport.appeal_refused(who, event, coalesce(refusal, 'validation_failed'), 'reason_catalogue', p_id);
    END IF;
    IF p_state = 'accepted' AND a.dimension = 'reviewed_practical_competency' THEN
        -- Only the decision that still stands can be reviewed again.
        IF a.decision_id IS NULL OR EXISTS (SELECT 1 FROM competency.decision n
                WHERE (n.tenant_id, n.supersedes_id) = (a.tenant_id, a.decision_id)) THEN
            RETURN passport.appeal_refused(who, event, 'state_conflict', 'no_standing_decision', p_id);
        END IF;
    ELSIF p_state = 'accepted' THEN
        SELECT c.id INTO correction FROM "import".correction c
        JOIN "import".correction_decision d ON (d.tenant_id, d.correction_id) = (c.tenant_id, c.id)
        WHERE (c.tenant_id, c.program_id, c.trainee_id, d.decision) = (a.tenant_id, a.program_id, a.trainee_id, 'approved')
          AND d.decided_at > a.submitted_at AND c.skill_version_id IS NOT NULL
          AND competency.same_skill(a.tenant_id, a.skill_id, c.skill_version_id)
          AND (a.batch_id IS NULL OR c.batch_id = a.batch_id)
          AND a.dimension IN ('learning_improvement', 'threshold_attainment', 'evidence_sufficiency')
        ORDER BY d.decided_at DESC, c.id LIMIT 1;
        IF correction IS NULL THEN
            RETURN passport.appeal_refused(who, event, 'state_conflict', 'no_approved_correction', p_id);
        END IF;
    END IF;
    INSERT INTO passport.appeal_event VALUES (a.tenant_id, a.id, head.version + 1, p_state, actor.user_id,
        actor.active_role, a.original_decided_by, p_code, p_note, correction, clock_timestamp());
    PERFORM passport.appeal_audit(actor.tenant_id, actor.user_id, actor.active_role, event, a.id, event, 'succeeded',
                                  p_code, standing);
    RETURN jsonb_build_object('resource', passport.appeal_view(a, 'staff'));
END $$;

-- API-PP-08: the requester's own appeal, or the scope of a member of staff.
CREATE FUNCTION app.m10_read_appeal(proof text, p_id uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; who jsonb; a passport.correction_appeal; own core.trainee_account; allowed boolean;
        event constant text := 'appeal.read';
BEGIN
    IF session_user <> 'qisha_app' THEN
        RAISE EXCEPTION 'Appeal unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN passport.appeal_refused(NULL, event, 'unauthenticated');
    END IF;
    who := to_jsonb(actor);
    IF actor.active_role NOT IN ('MEOfficer', 'TrainingManager', 'ExpertApprover', 'Trainee') THEN
        RETURN passport.appeal_refused(who, event, 'forbidden', 'no_rule', p_id);
    END IF;
    SELECT * INTO a FROM passport.correction_appeal x WHERE (x.tenant_id, x.id) = (actor.tenant_id, p_id);
    IF a.id IS NULL THEN
        allowed := false;
    ELSIF actor.active_role = 'Trainee' THEN
        SELECT * INTO own FROM passport.appeal_account(who);
        allowed := a.submitted_by = actor.user_id AND own.trainee_in_program_id IS NOT DISTINCT FROM a.trainee_id;
    ELSE
        allowed := passport.appeal_duty(who, a.program_id, a.cohort_id, a.group_id)
            AND (actor.active_role <> 'ExpertApprover' OR EXISTS (SELECT 1 FROM passport.appeal_event e
                WHERE (e.tenant_id, e.appeal_id, e.state) = (a.tenant_id, a.id, 'escalated')));
    END IF;
    IF allowed IS NOT TRUE THEN
        RETURN passport.appeal_refused(who, event, 'not_found', 'scope_denied', p_id);
    ELSIF actor.active_role <> 'Trainee' THEN
        PERFORM passport.appeal_audit(actor.tenant_id, actor.user_id, actor.active_role, event, a.id, event,
                                      'permitted', NULL);
    END IF;
    RETURN jsonb_build_object('resource', passport.appeal_view(a, CASE actor.active_role
        WHEN 'Trainee' THEN 'own' WHEN 'TrainingManager' THEN 'summary' ELSE 'staff' END));
END $$;

-- How many appeals one page of the caller's queue examines at most: each needs its parties.
CREATE FUNCTION passport.appeal_scan_limit() RETURNS integer
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$ SELECT 200 $$;

-- API-PP-06 for a Trainee (p_own) and API-PP-07 for staff, in identifier order. p_mine keeps what
-- the caller could decide now. Each scope is authorized once, before any row is counted. 'after' is
-- the last appeal examined when the bound stopped the page: the next one continues there.
CREATE FUNCTION app.m10_list_appeals(proof text, p_own boolean, p_state text, p_mine boolean, p_after uuid, p_limit integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; who jsonb; own core.trainee_account; scope record; held jsonb := '[]'; found_rows jsonb;
        last uuid; bound integer := CASE WHEN p_mine THEN passport.appeal_scan_limit() ELSE p_limit END;
        event constant text := 'appeal.read';
BEGIN
    IF session_user <> 'qisha_app' OR p_own IS NULL OR p_mine IS NULL OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 201 THEN
        RAISE EXCEPTION 'Appeal unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN
        RETURN passport.appeal_refused(NULL, event, 'unauthenticated');
    END IF;
    who := to_jsonb(actor);
    IF p_own AND actor.active_role <> 'Trainee'
       OR NOT p_own AND actor.active_role NOT IN ('MEOfficer', 'TrainingManager', 'ExpertApprover') THEN
        RETURN passport.appeal_refused(who, event, 'forbidden', 'no_rule');
    END IF;
    IF p_own THEN
        SELECT * INTO own FROM passport.appeal_account(who);
        IF NOT FOUND THEN
            RETURN passport.appeal_refused(who, event, 'forbidden', 'scope_denied');
        END IF;
    ELSE
        FOR scope IN SELECT DISTINCT a.program_id, a.cohort_id, a.group_id FROM passport.correction_appeal a
                     WHERE a.tenant_id = actor.tenant_id LOOP
            IF passport.appeal_duty(who, scope.program_id, scope.cohort_id, scope.group_id) THEN
                held := held || to_jsonb(scope);
            END IF;
        END LOOP;
    END IF;
    WITH candidate AS MATERIALIZED (
        SELECT a FROM passport.correction_appeal a
        JOIN LATERAL (SELECT e.state FROM passport.appeal_event e WHERE (e.tenant_id, e.appeal_id) = (a.tenant_id, a.id)
                      ORDER BY e.version DESC LIMIT 1) head ON true
        WHERE a.tenant_id = actor.tenant_id AND (p_after IS NULL OR a.id > p_after)
          AND (p_state IS NULL OR head.state = p_state)
          AND CASE WHEN p_own THEN a.submitted_by = actor.user_id AND a.trainee_id = own.trainee_in_program_id
              ELSE EXISTS (SELECT 1 FROM jsonb_to_recordset(held) h(program_id uuid, cohort_id uuid, group_id uuid)
                           WHERE (h.program_id, h.cohort_id, h.group_id) = (a.program_id, a.cohort_id, a.group_id)) END
          AND (actor.active_role <> 'ExpertApprover' OR EXISTS (SELECT 1 FROM passport.appeal_event e
               WHERE (e.tenant_id, e.appeal_id, e.state) = (a.tenant_id, a.id, 'escalated')))
          AND (NOT p_mine OR CASE actor.active_role
                   WHEN 'ExpertApprover' THEN head.state = 'escalated'
                   WHEN 'MEOfficer' THEN head.state IN ('submitted', 'pending_reviewer') AND NOT passport.appeal_impact(a)
                   ELSE false END
               AND a.submitted_by <> actor.user_id)
        ORDER BY a.id LIMIT bound
    ), page AS MATERIALIZED (
        SELECT c.a FROM candidate c
        WHERE NOT p_mine OR decision.independence((c.a).tenant_id, actor.user_id, passport.appeal_parties(
            (c.a).tenant_id, (c.a).program_id, (c.a).trainee_id, (c.a).skill_id, (c.a).submitted_at)) = 'clear'
        ORDER BY (c.a).id LIMIT p_limit
    )
    SELECT coalesce(jsonb_agg(passport.appeal_view(page.a, CASE WHEN p_own THEN 'own'
               WHEN actor.active_role = 'TrainingManager' THEN 'summary' ELSE 'staff' END) ORDER BY (page.a).id), '[]'),
           CASE WHEN p_mine AND count(*) < p_limit AND (SELECT count(*) FROM candidate) = bound
                THEN (SELECT (c.a).id FROM candidate c ORDER BY (c.a).id DESC LIMIT 1) END
    INTO found_rows, last FROM page;
    IF NOT p_own AND actor.active_role <> 'TrainingManager' AND found_rows <> '[]' THEN
        PERFORM passport.appeal_audit(actor.tenant_id, actor.user_id, actor.active_role, event, NULL, event,
                                      'permitted', NULL);
    END IF;
    RETURN jsonb_build_object('data', found_rows, 'after', last);
END $$;

-- A command that failed in the database left nothing behind, not even its denial. The caller records
-- that here, in a new transaction.
CREATE FUNCTION app.m10_record_appeal_fault(proof text, p_event text, p_appeal uuid) RETURNS void
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    IF session_user <> 'qisha_app' OR p_event IS NULL
       OR p_event NOT IN ('appeal.submitted', 'appeal.decided', 'appeal.escalated', 'appeal.read') THEN
        RAISE EXCEPTION 'Appeal unavailable' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF FOUND THEN
        PERFORM passport.appeal_audit(actor.tenant_id, actor.user_id, actor.active_role, p_event, p_appeal, p_event,
                                      'failed', 'storage_refused');
    END IF;
END $$;

-- What a score counts as now. The original stays in competency.assessor_score.
CREATE FUNCTION competency.standing_value(t uuid, p_score uuid, p_original text) RETURNS text
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT coalesce((SELECT n.value FROM competency.score_successor n WHERE (n.tenant_id, n.score_id) = (t, p_score)
                     ORDER BY n.revision DESC LIMIT 1), p_original)
$$;

-- Appends a corrected score under an accepted appeal on the decision that rests on it. The Expert who
-- accepted the appeal is its handler, and was proven to be neither its decider nor an assessor.
-- No route calls this: no contract says who enters the corrected value or where, and AppealDecision
-- carries none. It is not executable by the application.
CREATE FUNCTION competency.append_score_successor(t uuid, p_appeal uuid, p_score uuid, p_value text) RETURNS integer
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE accepted record; score competency.assessor_score; standing text; made integer;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(p_score::text, 70));
    SELECT a.decision_id, e.actor_id INTO accepted FROM passport.correction_appeal a
    JOIN passport.appeal_event e ON (e.tenant_id, e.appeal_id, e.state) = (a.tenant_id, a.id, 'accepted')
    WHERE (a.tenant_id, a.id) = (t, p_appeal) AND NOT EXISTS (SELECT 1 FROM competency.decision n
        WHERE (n.tenant_id, n.supersedes_id) = (a.tenant_id, a.decision_id));
    SELECT x.* INTO score FROM competency.assessor_score x JOIN competency.decision_score used
        ON (used.tenant_id, used.score_id, used.decision_id) = (x.tenant_id, x.id, accepted.decision_id)
    WHERE (x.tenant_id, x.id) = (t, p_score);
    standing := competency.standing_value(t, p_score, score.value);
    IF accepted.decision_id IS NULL OR score.id IS NULL OR p_value IS NULL OR p_value = standing
       OR NOT EXISTS (SELECT 1 FROM defs.skill_version r
            CROSS JOIN LATERAL jsonb_array_elements(r.content->'indicators') i
            JOIN LATERAL jsonb_array_elements(r.content->'scales') s ON s->>'code' = i->>'scale'
            WHERE (r.tenant_id, r.id) = (t, score.rubric_id) AND i->>'code' = score.indicator_code
              AND competency.permitted(s, to_jsonb(p_value))) THEN
        RAISE EXCEPTION 'Score correction refused' USING ERRCODE = '23514';
    END IF;
    INSERT INTO competency.score_successor
    SELECT t, p_score, coalesce(max(n.revision), 0) + 1, p_value, p_appeal, accepted.actor_id, clock_timestamp()
    FROM competency.score_successor n WHERE (n.tenant_id, n.score_id) = (t, p_score)
    RETURNING revision INTO made;
    RETURN made;
END $$;

-- A corrected score lets the Expert decide again on the occurrence of the standing decision.
CREATE FUNCTION competency.corrected_since(t uuid, p_decision uuid, p_occurrence uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM competency.decision d
        JOIN passport.correction_appeal a ON (a.tenant_id, a.decision_id) = (d.tenant_id, d.id)
        JOIN competency.score_successor n ON (n.tenant_id, n.appeal_id) = (a.tenant_id, a.id)
        WHERE (d.tenant_id, d.id, d.occurrence_id) = (t, p_decision, p_occurrence))
$$;

-- Each function keeps the rest of its text: only these expressions are replaced, a fixed number of times.
DO $$
DECLARE target record; body text;
BEGIN
    FOR target IN SELECT * FROM (VALUES
            ('competency.ratings(uuid,uuid,uuid,uuid)', 'x.value', 'competency.standing_value(x.tenant_id, x.id, x.value)', 1),
            ('competency.needs_re_review_by_scores(uuid,uuid)', 'x.value',
             'competency.standing_value(x.tenant_id, x.id, x.value)', 2),
            ('app.m10_read_scores(text,uuid,uuid)', 'h.value', 'competency.standing_value(h.tenant_id, h.id, h.value)', 1),
            ('app.m10_decide(text,text,text,jsonb)', 'x.value', 'competency.standing_value(x.tenant_id, x.id, x.value)', 2),
            ('app.m10_decide(text,text,text,jsonb)', 'IF (latest.id IS NOT NULL AND NOT EXISTS (',
             'IF (latest.id IS NOT NULL AND NOT competency.corrected_since(actor.tenant_id, latest.id, occurrence)'
             ' AND NOT EXISTS (', 1)) made(name, old, new, times) LOOP
        body := pg_get_functiondef(target.name::regprocedure);
        IF (length(body) - length(replace(body, target.old, ''))) / length(target.old) <> target.times THEN
            RAISE EXCEPTION 'Unexpected definition of %', target.name;
        END IF;
        EXECUTE replace(body, target.old, target.new);
    END LOOP;
END $$;

-- As in 064, plus an accepted appeal on the decision itself (FR-236).
CREATE OR REPLACE FUNCTION competency.needs_re_review(p_tenant uuid, p_decision uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT competency.needs_re_review_by_scores(p_tenant, p_decision) OR EXISTS (
        SELECT 1 FROM competency.decision d
        JOIN measure.observation_version v ON (v.tenant_id, v.trainee_id) = (d.tenant_id, d.trainee_id)
        WHERE (d.tenant_id, d.id) = (p_tenant, p_decision) AND v.recorded_at > d.decided_at
          AND competency.same_skill(p_tenant, d.skill_id, v.skill_version_id))
    OR EXISTS (
        SELECT 1 FROM passport.correction_appeal a
        JOIN passport.appeal_event e ON (e.tenant_id, e.appeal_id, e.state) = (a.tenant_id, a.id, 'accepted')
        WHERE (a.tenant_id, a.decision_id) = (p_tenant, p_decision))
$$;

DO $$
DECLARE made regprocedure;
BEGIN
    FOR made IN SELECT p.oid FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = 'passport' AND p.proname LIKE 'appeal\_%'
                   OR n.nspname = 'competency' AND p.proname IN ('standing_value', 'append_score_successor', 'corrected_since')
                   OR n.nspname = 'app' AND p.proname IN ('m10_submit_appeal', 'm10_decide_appeal', 'm10_read_appeal',
                                                          'm10_list_appeals', 'm10_record_appeal_fault') LOOP
        EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC, qisha_app', made);
        IF made::text LIKE 'app.%' THEN
            EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO qisha_app', made);
        END IF;
    END LOOP;
END $$;
RESET ROLE;
