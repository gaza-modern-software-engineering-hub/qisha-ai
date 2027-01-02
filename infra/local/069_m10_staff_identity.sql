-- PR51: competency separation of duties reads people from the staff identity registry (025).
-- Disposable profile only. Requires 025, 053, 064 and 068.
--
-- 053 kept its own account-to-person table because the registry was not on its base. That table goes.
-- Two accounts are one person when the registry ever connected them, as in decision.independence, so a
-- binding corrected after a rating still counts. An account without a current binding is nobody, and
-- nobody may rate, read or decide.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
    -- Dropping a binding that the registry does not hold would lose who a rating belongs to.
    IF EXISTS (SELECT 1 FROM competency.person_binding b WHERE NOT EXISTS (
            SELECT 1 FROM int001_private.identity_staff_binding_event e
            WHERE (e.tenant_id, e.account_id, e.person_id) = (b.tenant_id, b.user_id, b.person_id))) THEN
        RAISE EXCEPTION 'Record every competency person binding in the staff identity registry first';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- One name for everyone the registry ever connected to this person.
CREATE FUNCTION competency.person_key(p_tenant uuid, p_person uuid) RETURNS uuid
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT known.person_id FROM int001_private.identity_staff_persons(p_tenant, NULL, p_person) known
    ORDER BY known.person_id LIMIT 1
$$;
CREATE OR REPLACE FUNCTION competency.person_of(p_tenant uuid, p_user uuid) RETURNS uuid
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT CASE WHEN latest.operation <> 'revoke' THEN competency.person_key(p_tenant, latest.person_id) END
    FROM (SELECT e.operation, e.person_id FROM int001_private.identity_staff_binding_event e
          WHERE (e.tenant_id, e.account_id) = (p_tenant, p_user) ORDER BY e.revision DESC LIMIT 1) latest
$$;
DROP TABLE competency.person_binding;

-- Two complete rating sets of one person are one assessor, so no decision can rest on both.
CREATE FUNCTION competency.assessors_merged(p_tenant uuid, p_trainee uuid, p_rubric uuid, p_occurrence uuid)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT count(*) > count(DISTINCT competency.person_key(s.tenant_id, s.person_id)) FROM competency.assessor_slot s
    WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id) = (p_tenant, p_trainee, p_rubric, p_occurrence)
$$;

-- Stored rows keep the person as recorded, so the comparisons resolve it. Each function keeps the rest
-- of its text: only these expressions are replaced, a fixed number of times.
DO $$
DECLARE target record; body text;
BEGIN
    FOR target IN SELECT * FROM (VALUES
            ('app.m10_record_score(text,text,text,jsonb)', 'e.person_id', 'competency.person_key(e.tenant_id, e.person_id)', 1),
            ('app.m10_record_score(text,text,text,jsonb)', 'd.decided_by_person',
             'competency.person_key(d.tenant_id, d.decided_by_person)', 1),
            ('app.m10_record_score(text,text,text,jsonb)', 'x.person_id', 'competency.person_key(x.tenant_id, x.person_id)', 3),
            ('app.m10_record_score(text,text,text,jsonb)', 's.person_id', 'competency.person_key(s.tenant_id, s.person_id)', 1),
            ('app.m10_read_scores(text,uuid,uuid)', 'x.person_id', 'competency.person_key(x.tenant_id, x.person_id)', 1),
            ('app.m10_decide(text,text,text,jsonb)', 'x.person_id', 'competency.person_key(x.tenant_id, x.person_id)', 1),
            ('app.m10_decide(text,text,text,jsonb)', 'ratings := competency.ratings(',
             'IF competency.assessors_merged(actor.tenant_id, trainee, rubric.id, occurrence) THEN'
             ' RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, ''C'', ''conflict'', trainee);'
             ' END IF; ratings := competency.ratings(', 1)) made(name, old, new, times) LOOP
        body := pg_get_functiondef(target.name::regprocedure);
        IF (length(body) - length(replace(body, target.old, ''))) / length(target.old) <> target.times THEN
            RAISE EXCEPTION 'Unexpected definition of %', target.name;
        END IF;
        EXECUTE replace(body, target.old, target.new);
    END LOOP;
END $$;

-- A rubric is approved by another person than its drafter, not only by another account.
CREATE FUNCTION competency.independent_approver(p_tenant uuid, p_drafter uuid, p_approver uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT coalesce(competency.person_of(p_tenant, p_drafter) <> competency.person_of(p_tenant, p_approver), false)
$$;
CREATE FUNCTION competency.guard_rubric_approver() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF NOT competency.independent_approver(NEW.tenant_id, NEW.drafted_by, NEW.approved_by) THEN
        RAISE EXCEPTION 'A rubric needs an approver who is provably not its drafter' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER competency_rubric_approver BEFORE UPDATE ON defs.skill_version
    FOR EACH ROW WHEN (NEW.kind = 'rubrics' AND NEW.status = 'approved' AND OLD.status IS DISTINCT FROM 'approved')
    EXECUTE FUNCTION competency.guard_rubric_approver();

-- Lets the definition command refuse and audit before the trigger does.
CREATE FUNCTION app.m04_rubric_approver_independent(p_rubric uuid, p_approver uuid) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    RETURN EXISTS (SELECT 1 FROM defs.skill_version s
        WHERE (s.tenant_id, s.id, s.kind) = (app.current_tenant(), p_rubric, 'rubrics')
          AND competency.independent_approver(s.tenant_id, s.drafted_by, p_approver));
END;
$$;

REVOKE ALL ON FUNCTION competency.person_key(uuid, uuid), competency.person_of(uuid, uuid),
    competency.assessors_merged(uuid, uuid, uuid, uuid), competency.independent_approver(uuid, uuid, uuid),
    competency.guard_rubric_approver(), app.m04_rubric_approver_independent(uuid, uuid) FROM PUBLIC, qisha_app;
GRANT EXECUTE ON FUNCTION app.m04_rubric_approver_independent(uuid, uuid) TO qisha_app;
RESET ROLE;
