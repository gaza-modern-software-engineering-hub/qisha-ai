-- PR50 slices 3-4: assessor scores, evidence read, reviewed competency decision and its read.
-- Disposable profile only. Requires 053_m10_competency.sql and 007_s1_bl_002_roster.sql.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
-- A score names one membership of one trainee, never another member of the same roster.
ALTER TABLE core.roster_membership ADD CONSTRAINT competency_member_trainee
    UNIQUE (tenant_id, roster_id, id, trainee_id);
SET ROLE qisha_f05_03_owner;

-- Rubric duty and review scope are cohort-wide: a program-wide rubric could never be approved.
ALTER TABLE defs.skill_version ADD CONSTRAINT competency_cohort_check
    CHECK (kind NOT IN ('rubrics', 'assessment-occurrences') OR (cohort_id IS NOT NULL AND group_id IS NULL));

-- Canonical person behind an account. Seam for the institutional staff identity registry, which is
-- not on the base branch: written by a maintainer only, and an unbound account can do nothing.
CREATE TABLE competency.person_binding (
    tenant_id uuid NOT NULL,
    user_id uuid NOT NULL,
    person_id uuid NOT NULL,
    authority_reference text NOT NULL CHECK (authority_reference ~ '[^[:space:]]'),
    PRIMARY KEY (tenant_id, user_id),
    FOREIGN KEY (tenant_id, user_id) REFERENCES core.user_account (tenant_id, id)
);
CREATE FUNCTION competency.person_of(p_tenant uuid, p_user uuid) RETURNS uuid
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT b.person_id FROM competency.person_binding b WHERE (b.tenant_id, b.user_id) = (p_tenant, p_user);
$$;

-- "Latest" is the occurrence window start, then the approval order. Neither can change afterwards.
CREATE TABLE competency.occurrence_order (
    tenant_id uuid NOT NULL,
    occurrence_id uuid NOT NULL,
    opens_at timestamptz NOT NULL,
    approval_seq bigint GENERATED ALWAYS AS IDENTITY,
    PRIMARY KEY (tenant_id, occurrence_id),
    FOREIGN KEY (tenant_id, occurrence_id) REFERENCES defs.skill_version (tenant_id, id)
);

CREATE TABLE competency.assessor_score (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    roster_id uuid NOT NULL,
    membership_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    rubric_id uuid NOT NULL,
    rubric_sha256 text NOT NULL,
    skill_id uuid NOT NULL,
    instrument_id uuid NOT NULL,
    occurrence_id uuid NOT NULL,
    indicator_code text NOT NULL,
    value text NOT NULL,
    assessor_id uuid NOT NULL,
    person_id uuid NOT NULL,
    synthetic boolean NOT NULL,
    recorded_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, person_id, trainee_id, rubric_id, occurrence_id, indicator_code),
    UNIQUE (tenant_id, id, trainee_id, rubric_id, occurrence_id, membership_id, synthetic),
    FOREIGN KEY (tenant_id, program_id, roster_id) REFERENCES core.roster_version (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, roster_id, membership_id, trainee_id)
        REFERENCES core.roster_membership (tenant_id, roster_id, id, trainee_id),
    FOREIGN KEY (tenant_id, program_id, trainee_id) REFERENCES core.trainee_in_program (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, rubric_id) REFERENCES defs.skill_version (tenant_id, id),
    FOREIGN KEY (tenant_id, skill_id) REFERENCES defs.skill_version (tenant_id, id),
    FOREIGN KEY (tenant_id, instrument_id) REFERENCES defs.skill_version (tenant_id, id),
    FOREIGN KEY (tenant_id, occurrence_id) REFERENCES competency.occurrence_order (tenant_id, occurrence_id),
    FOREIGN KEY (tenant_id, assessor_id) REFERENCES core.user_account (tenant_id, id)
);

-- A slot is taken only by a complete set, so a partial submission blocks nobody.
CREATE TABLE competency.assessor_slot (
    tenant_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    rubric_id uuid NOT NULL,
    occurrence_id uuid NOT NULL,
    assessor_id uuid NOT NULL,
    person_id uuid NOT NULL,
    additional boolean NOT NULL,
    completed_at timestamptz NOT NULL,
    UNIQUE (tenant_id, trainee_id, rubric_id, occurrence_id, person_id),
    PRIMARY KEY (tenant_id, trainee_id, rubric_id, occurrence_id, assessor_id),
    FOREIGN KEY (tenant_id, assessor_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, occurrence_id) REFERENCES competency.occurrence_order (tenant_id, occurrence_id)
);
CREATE UNIQUE INDEX one_additional_assessor ON competency.assessor_slot
    (tenant_id, trainee_id, rubric_id, occurrence_id) WHERE additional;

CREATE TABLE competency.decision (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    membership_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    skill_id uuid NOT NULL,
    rubric_id uuid NOT NULL,
    rubric_sha256 text NOT NULL,
    rubric_content jsonb NOT NULL,
    occurrence_id uuid NOT NULL,
    supersedes_id uuid,
    decision text NOT NULL CHECK (decision IN ('reviewed_met', 'reviewed_not_met')),
    reason_code text NOT NULL,
    outcome jsonb NOT NULL,
    ratings jsonb NOT NULL,
    ratings_sha256 text NOT NULL,
    decided_by uuid NOT NULL,
    decided_by_person uuid NOT NULL,
    decided_at timestamptz NOT NULL,
    synthetic boolean NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, id, trainee_id, rubric_id, occurrence_id, membership_id, synthetic),
    UNIQUE (tenant_id, supersedes_id),
    FOREIGN KEY (tenant_id, supersedes_id) REFERENCES competency.decision (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, trainee_id) REFERENCES core.trainee_in_program (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, rubric_id) REFERENCES defs.skill_version (tenant_id, id),
    FOREIGN KEY (tenant_id, skill_id) REFERENCES defs.skill_version (tenant_id, id),
    FOREIGN KEY (tenant_id, occurrence_id) REFERENCES competency.occurrence_order (tenant_id, occurrence_id),
    FOREIGN KEY (tenant_id, decided_by) REFERENCES core.user_account (tenant_id, id)
);
CREATE UNIQUE INDEX one_root_decision ON competency.decision (tenant_id, trainee_id, skill_id)
    WHERE supersedes_id IS NULL;

CREATE TABLE competency.decision_score (
    tenant_id uuid NOT NULL,
    decision_id uuid NOT NULL,
    score_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    rubric_id uuid NOT NULL,
    occurrence_id uuid NOT NULL,
    membership_id uuid NOT NULL,
    -- One classification along the whole chain: nothing synthetic can back an institutional decision.
    synthetic boolean NOT NULL,
    PRIMARY KEY (tenant_id, decision_id, score_id),
    FOREIGN KEY (tenant_id, decision_id, trainee_id, rubric_id, occurrence_id, membership_id, synthetic)
        REFERENCES competency.decision (tenant_id, id, trainee_id, rubric_id, occurrence_id, membership_id,
            synthetic),
    FOREIGN KEY (tenant_id, score_id, trainee_id, rubric_id, occurrence_id, membership_id, synthetic)
        REFERENCES competency.assessor_score (tenant_id, id, trainee_id, rubric_id, occurrence_id, membership_id,
            synthetic)
);

-- How a disagreement was resolved, apart from the untouched observations.
CREATE TABLE competency.resolution (
    tenant_id uuid NOT NULL,
    decision_id uuid NOT NULL,
    strategy text NOT NULL CHECK (strategy = 'additional_assessor'),
    disputed jsonb NOT NULL,
    additional_person uuid NOT NULL,
    designated_in_occurrence uuid NOT NULL,
    PRIMARY KEY (tenant_id, decision_id),
    FOREIGN KEY (tenant_id, decision_id) REFERENCES competency.decision (tenant_id, id)
);

CREATE TABLE competency.justification (
    tenant_id uuid NOT NULL,
    decision_id uuid NOT NULL,
    note text NOT NULL CHECK (char_length(note) BETWEEN 1 AND 1000
        AND note ~ '[^[:space:]]' AND note !~ '[[:cntrl:]]'),
    PRIMARY KEY (tenant_id, decision_id),
    FOREIGN KEY (tenant_id, decision_id) REFERENCES competency.decision (tenant_id, id)
);

-- Who has seen the evidence: a reader may not later add to it.
CREATE TABLE competency.evidence_access (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    actor_id uuid NOT NULL,
    person_id uuid NOT NULL,
    trainee_id uuid NOT NULL,
    skill_id uuid NOT NULL,
    read_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id)
);

CREATE TABLE competency.receipt (
    tenant_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('score', 'decision')),
    key text NOT NULL CHECK (char_length(key) BETWEEN 1 AND 128),
    request_sha256 bytea NOT NULL,
    resource_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, actor_id, operation, key),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id)
);

-- M15 decision reason catalogue. Global reference data: no tenant, no application access.
CREATE TABLE competency.reason_code (
    catalogue_id text NOT NULL,
    catalogue_version text NOT NULL,
    status text NOT NULL CHECK (status IN ('reviewed_met', 'reviewed_not_met')),
    code text NOT NULL,
    label_en text NOT NULL,
    label_ar text NOT NULL,
    decision_reference text NOT NULL,
    active boolean NOT NULL,
    PRIMARY KEY (catalogue_id, catalogue_version, status, code)
);
INSERT INTO competency.reason_code
SELECT 'm15.competency_decision', '1.0.0', v.status, v.code, v.label_en, v.label_ar,
       'PR50-controlled-amendment-A10', true
FROM (VALUES
    ('reviewed_met', 'competency_review_completed', 'Competency review completed', 'اكتملت مراجعة الكفاءة'),
    ('reviewed_not_met', 'competency_review_completed', 'Competency review completed', 'اكتملت مراجعة الكفاءة'),
    ('reviewed_not_met', 'competency_judgement_not_met', 'Reviewer judged the competency not met',
        'حكم المراجع بعدم تحقق الكفاءة')
) AS v(status, code, label_en, label_ar);

CREATE FUNCTION competency.reject_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Competency records are append-only' USING ERRCODE = '42501';
END;
$$;

-- A superuser can disable any trigger; the maintainer role may not empty these tables.
CREATE FUNCTION competency.reject_truncate() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT (SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user) THEN
        RAISE EXCEPTION 'Competency records cannot be truncated' USING ERRCODE = '42501';
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.occurrence_order
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.assessor_score
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.assessor_slot
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.decision
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.decision_score
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.justification
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.evidence_access
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.person_binding
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.resolution
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();
CREATE TRIGGER competency_append_only BEFORE UPDATE OR DELETE ON competency.receipt
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_change();

CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.occurrence_order
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.assessor_score
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.assessor_slot
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.decision
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.decision_score
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.justification
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.evidence_access
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.person_binding
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.resolution
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON defs.verification_environment
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON competency.receipt
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON defs.skill_version
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON defs.synthetic_tenant
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();
CREATE TRIGGER competency_no_truncate BEFORE TRUNCATE ON defs.rubric_activation
    FOR EACH STATEMENT EXECUTE FUNCTION competency.reject_truncate();

ALTER TABLE competency.occurrence_order ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.occurrence_order FORCE ROW LEVEL SECURITY;
ALTER TABLE competency.assessor_score ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.assessor_score FORCE ROW LEVEL SECURITY;
ALTER TABLE competency.assessor_slot ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.assessor_slot FORCE ROW LEVEL SECURITY;
ALTER TABLE competency.decision ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.decision FORCE ROW LEVEL SECURITY;
ALTER TABLE competency.decision_score ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.decision_score FORCE ROW LEVEL SECURITY;
ALTER TABLE competency.justification ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.justification FORCE ROW LEVEL SECURITY;
ALTER TABLE competency.evidence_access ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.evidence_access FORCE ROW LEVEL SECURITY;
ALTER TABLE competency.receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.receipt FORCE ROW LEVEL SECURITY;
CREATE POLICY competency_tenant ON competency.occurrence_order TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_tenant ON competency.assessor_score TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_tenant ON competency.assessor_slot TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_tenant ON competency.decision TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_tenant ON competency.decision_score TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_tenant ON competency.justification TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_tenant ON competency.evidence_access TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
ALTER TABLE competency.person_binding ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.person_binding FORCE ROW LEVEL SECURITY;
CREATE POLICY competency_tenant ON competency.person_binding TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
ALTER TABLE competency.resolution ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.resolution FORCE ROW LEVEL SECURITY;
CREATE POLICY competency_tenant ON competency.resolution TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_tenant ON competency.receipt TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());

-- Roster rows are visible to the owner only inside a competency command, so other
-- owner-run readers keep their own narrower restriction.
CREATE TABLE competency.read_context (
    backend integer NOT NULL,
    transaction_id bigint NOT NULL,
    tenant_id uuid NOT NULL,
    PRIMARY KEY (backend, transaction_id, tenant_id)
);
CREATE FUNCTION competency.reading(p_tenant uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM competency.read_context c
        WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current() AND c.tenant_id = p_tenant);
$$;
ALTER TABLE competency.read_context ENABLE ROW LEVEL SECURITY;
ALTER TABLE competency.read_context FORCE ROW LEVEL SECURITY;
CREATE POLICY competency_tenant ON competency.read_context TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY competency_reader ON core.roster_version FOR SELECT TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant() AND competency.reading(tenant_id));
CREATE POLICY competency_reader ON core.roster_membership FOR SELECT TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant() AND competency.reading(tenant_id));

-- Classification is derived from the gates, whoever inserts: there is no relabelling or copy path.
CREATE FUNCTION competency.guard_classification() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.synthetic IS DISTINCT FROM (competency.rubric_provenance(NEW.tenant_id, NEW.rubric_id) = 'synthetic')
       OR competency.rubric_provenance(NEW.tenant_id, NEW.rubric_id) IS NULL THEN
        RAISE EXCEPTION 'Classification does not match the gate' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER competency_classification BEFORE INSERT ON competency.assessor_score
    FOR EACH ROW EXECUTE FUNCTION competency.guard_classification();
CREATE TRIGGER competency_classification BEFORE INSERT ON competency.decision
    FOR EACH ROW EXECUTE FUNCTION competency.guard_classification();

CREATE FUNCTION competency.order_occurrence() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO competency.occurrence_order (tenant_id, occurrence_id, opens_at)
    VALUES (NEW.tenant_id, NEW.id, (NEW.content->>'opens_at')::timestamptz);
    RETURN NULL;
END;
$$;
CREATE TRIGGER competency_occurrence_order AFTER UPDATE ON defs.skill_version
    FOR EACH ROW WHEN (NEW.kind = 'assessment-occurrences' AND NEW.status = 'approved'
        AND OLD.status IS DISTINCT FROM 'approved')
    EXECUTE FUNCTION competency.order_occurrence();

CREATE FUNCTION competency.designee_assigned(p_tenant uuid, p_program uuid, p_cohort uuid, content jsonb)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT NOT content ? 'additional_assessor_id' OR EXISTS (SELECT 1 FROM core.staff_assignment a
        WHERE (a.tenant_id, a.program_id, a.cohort_id, a.duty) = (p_tenant, p_program, p_cohort, 'assessor')
          AND a.user_id::text = content->>'additional_assessor_id'
          AND a.revoked_at IS NULL AND a.validity @> clock_timestamp()
          AND competency.person_of(a.tenant_id, a.user_id) IS NOT NULL);
$$;
CREATE FUNCTION competency.guard_designee() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF NOT competency.designee_assigned(NEW.tenant_id, NEW.program_id, NEW.cohort_id, NEW.content) THEN
        RAISE EXCEPTION 'Designated assessor is not a bound, assigned assessor' USING ERRCODE = '23P01';
    END IF;
    RETURN NEW;
END;
$$;
-- Lets the definition command refuse with a state conflict before the trigger does.
CREATE FUNCTION app.m04_occurrence_approvable(p_occurrence uuid) RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    RETURN EXISTS (SELECT 1 FROM defs.skill_version s
        WHERE (s.tenant_id, s.id, s.kind) = (app.current_tenant(), p_occurrence, 'assessment-occurrences')
          AND competency.designee_assigned(s.tenant_id, s.program_id, s.cohort_id, s.content));
END;
$$;
CREATE TRIGGER competency_designee BEFORE UPDATE ON defs.skill_version
    FOR EACH ROW WHEN (NEW.kind = 'assessment-occurrences' AND NEW.status = 'approved'
        AND OLD.status IS DISTINCT FROM 'approved')
    EXECUTE FUNCTION competency.guard_designee();

-- Refusals are returned, never raised, so the audit event commits.
CREATE FUNCTION competency.audit(
    p_tenant uuid, p_actor uuid, p_role text, p_event text, p_resource uuid, p_action text, p_outcome text,
    p_reason text, p_synthetic boolean DEFAULT false
) RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, reason_code, versions)
    VALUES (p_tenant, gen_random_uuid()::text, clock_timestamp(), p_event, p_actor::text, p_role,
        'R20', p_resource::text, p_action, p_outcome, p_reason,
        CASE WHEN p_synthetic THEN ARRAY['synthetic'] ELSE '{}'::text[] END);
$$;

CREATE FUNCTION competency.refuse(
    p_tenant uuid, p_actor uuid, p_role text, p_action text, p_code text, p_target uuid DEFAULT NULL
) RETURNS jsonb LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    PERFORM competency.audit(p_tenant, p_actor, p_role, 'access.decision', p_target, p_action, 'denied', p_code,
        EXISTS (SELECT 1 FROM defs.synthetic_tenant t WHERE t.tenant_id = p_tenant));
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    RETURN jsonb_build_object('refusal', p_code);
END;
$$;

CREATE FUNCTION competency.holds_duty(
    p_tenant uuid, p_user uuid, p_program uuid, p_cohort uuid, p_group uuid, p_duty text
) RETURNS boolean LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM core.staff_assignment a
        WHERE (a.tenant_id, a.user_id, a.program_id, a.cohort_id, a.duty)
                = (p_tenant, p_user, p_program, p_cohort, p_duty)
          AND (a.group_id IS NULL OR a.group_id = p_group)
          AND a.revoked_at IS NULL AND a.validity @> clock_timestamp());
$$;

-- Any trainer duty ever held over any cohort the trainee belonged to (SOD-05).
CREATE FUNCTION competency.has_trained(p_tenant uuid, p_user uuid, p_program uuid, p_trainee uuid)
RETURNS boolean LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM core.roster_membership m
        JOIN core.roster_version r ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
        JOIN core.staff_assignment a
            ON (a.tenant_id, a.program_id, a.cohort_id) = (r.tenant_id, r.program_id, r.cohort_id)
        WHERE (m.tenant_id, m.program_id, m.trainee_id) = (p_tenant, p_program, p_trainee)
          AND (a.user_id = p_user OR competency.person_of(p_tenant, a.user_id)
                = competency.person_of(p_tenant, p_user))
          AND a.duty = 'trainer');
$$;

-- Separation of duties cannot be proven while any staff account around the trainee has no person.
CREATE FUNCTION competency.unbound_staff(p_tenant uuid, p_program uuid, p_trainee uuid, p_duties text[])
RETURNS boolean LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM core.roster_membership m
        JOIN core.roster_version r ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
        JOIN core.staff_assignment a
            ON (a.tenant_id, a.program_id, a.cohort_id) = (r.tenant_id, r.program_id, r.cohort_id)
        WHERE (m.tenant_id, m.program_id, m.trainee_id) = (p_tenant, p_program, p_trainee)
          AND a.duty = ANY (p_duties) AND competency.person_of(p_tenant, a.user_id) IS NULL);
$$;

-- The approved rubric, only while its canonical bytes and its permission to be used still hold.
CREATE FUNCTION competency.usable_rubric(p_tenant uuid, p_rubric uuid) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT s.content FROM defs.skill_version s
    WHERE (s.tenant_id, s.id, s.kind, s.status) = (p_tenant, p_rubric, 'rubrics', 'approved')
      AND s.content_sha256 = encode(sha256(convert_to(s.content_canonical, 'UTF8')), 'hex')
      AND s.content = s.content_canonical::jsonb
      AND competency.rubric_provenance(p_tenant, p_rubric) IS NOT NULL
      -- Evidence is observed performance only, from definitions that are still approved.
      AND EXISTS (SELECT 1 FROM defs.skill_version i
            WHERE (i.tenant_id, i.id::text, i.kind, i.status)
                    = (p_tenant, s.content->>'instrument_version_id', 'instruments', 'approved')
              AND i.content->>'measurement_type' = 'observed_performance')
      AND EXISTS (SELECT 1 FROM defs.skill_version k
            WHERE (k.tenant_id, k.id::text, k.kind, k.status)
                    = (p_tenant, s.content->>'skill_version_id', 'skills', 'approved'));
$$;

-- The latest occurrence with anything recorded for the trainee and skill, by immutable order. It is
-- current only while still approved and holding a complete set for this rubric; never an earlier one.
CREATE FUNCTION competency.current_occurrence(p_tenant uuid, p_trainee uuid, p_rubric uuid, p_required integer)
RETURNS uuid LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT latest.occurrence_id FROM (
        SELECT o.occurrence_id FROM competency.occurrence_order o
        JOIN competency.assessor_score x ON (x.tenant_id, x.occurrence_id) = (o.tenant_id, o.occurrence_id)
        JOIN defs.skill_version r ON (r.tenant_id, r.id) = (p_tenant, p_rubric)
        WHERE (x.tenant_id, x.trainee_id, x.skill_id)
            = (p_tenant, p_trainee, (r.content->>'skill_version_id')::uuid)
        ORDER BY o.opens_at DESC, o.approval_seq DESC LIMIT 1) latest
    WHERE (SELECT count(*) FROM competency.assessor_slot s
            WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id)
                = (p_tenant, p_trainee, p_rubric, latest.occurrence_id) AND NOT s.additional) >= p_required
      AND EXISTS (SELECT 1 FROM defs.skill_version v
            WHERE (v.tenant_id, v.id, v.status) = (p_tenant, latest.occurrence_id, 'approved'));
$$;

-- Re-review: a later complete set for the same skill under any rubric, a rubric or occurrence that is
-- no longer approved, or a later recorded mandatory failure against an approval.
CREATE FUNCTION competency.needs_re_review(p_tenant uuid, p_decision uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT EXISTS (
        SELECT 1 FROM competency.decision d
        JOIN competency.occurrence_order was ON (was.tenant_id, was.occurrence_id) = (d.tenant_id, d.occurrence_id)
        JOIN competency.assessor_score x
            ON (x.tenant_id, x.trainee_id, x.skill_id) = (d.tenant_id, d.trainee_id, d.skill_id)
        JOIN competency.occurrence_order later
            ON (later.tenant_id, later.occurrence_id) = (x.tenant_id, x.occurrence_id)
        JOIN defs.skill_version r ON (r.tenant_id, r.id) = (x.tenant_id, x.rubric_id)
        WHERE (d.tenant_id, d.id) = (p_tenant, p_decision)
          AND (later.opens_at, later.approval_seq) > (was.opens_at, was.approval_seq)
          AND (SELECT count(*) FROM competency.assessor_slot s
               WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id)
                   = (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id) AND NOT s.additional)
              >= (r.content->'assessors'->>'required')::integer)
    OR EXISTS (
        SELECT 1 FROM competency.decision d
        JOIN defs.skill_version v ON v.tenant_id = d.tenant_id AND v.id IN (d.rubric_id, d.occurrence_id)
        WHERE (d.tenant_id, d.id) = (p_tenant, p_decision) AND v.status <> 'approved')
    OR EXISTS (
        SELECT 1 FROM competency.decision d
        JOIN competency.occurrence_order was ON (was.tenant_id, was.occurrence_id) = (d.tenant_id, d.occurrence_id)
        JOIN competency.assessor_score x
            ON (x.tenant_id, x.trainee_id, x.skill_id) = (d.tenant_id, d.trainee_id, d.skill_id)
        JOIN competency.occurrence_order later
            ON (later.tenant_id, later.occurrence_id) = (x.tenant_id, x.occurrence_id)
        JOIN defs.skill_version r ON (r.tenant_id, r.id) = (x.tenant_id, x.rubric_id)
        JOIN jsonb_array_elements(r.content->'indicators') i ON i->>'code' = x.indicator_code AND i ? 'pass'
        WHERE (d.tenant_id, d.id) = (p_tenant, p_decision) AND d.decision = 'reviewed_met'
          AND (later.opens_at, later.approval_seq) > (was.opens_at, was.approval_seq)
          AND NOT CASE WHEN i->'pass' ? 'at_least'
                THEN x.value::numeric >= (i->'pass'->>'at_least')::numeric
                ELSE i->'pass'->'one_of' ? x.value END);
$$;

CREATE FUNCTION competency.ratings(p_tenant uuid, p_trainee uuid, p_rubric uuid, p_occurrence uuid)
RETURNS jsonb LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT coalesce(jsonb_agg(jsonb_build_object('assessor', s.person_id, 'additional', s.additional, 'values',
        (SELECT jsonb_object_agg(x.indicator_code, x.value) FROM competency.assessor_score x
         WHERE (x.tenant_id, x.assessor_id, x.trainee_id, x.rubric_id, x.occurrence_id)
             = (s.tenant_id, s.assessor_id, s.trainee_id, s.rubric_id, s.occurrence_id)))
        ORDER BY s.person_id), '[]')
    FROM competency.assessor_slot s
    WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id) = (p_tenant, p_trainee, p_rubric, p_occurrence);
$$;

CREATE FUNCTION competency.score_projection(p_tenant uuid, p_score uuid) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('id', x.id, 'assessor_role', 'Trainer', 'indicator_code', x.indicator_code,
        'value', x.value, 'recorded_at', x.recorded_at, 'synthetic', x.synthetic)
    FROM competency.assessor_score x WHERE (x.tenant_id, x.id) = (p_tenant, p_score);
$$;

CREATE FUNCTION competency.decision_projection(p_tenant uuid, p_decision uuid) RETURNS jsonb
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('id', d.id, 'decision', d.decision, 'rubric_version_id', d.rubric_id,
        'decided_by_role', 'ExpertApprover', 'decided_at', d.decided_at,
        'needs_re_review', competency.needs_re_review(p_tenant, p_decision), 'synthetic', d.synthetic)
    FROM competency.decision d WHERE (d.tenant_id, d.id) = (p_tenant, p_decision);
$$;

-- API-AS-07. The exclusive authority fence comes first and serializes every competency write.
CREATE FUNCTION app.m10_record_score(proof text, csrf text, idempotency_key text, request jsonb)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    actor record;
    rubric record;
    member record;
    previous record;
    content jsonb;
    occurrence jsonb;
    scale jsonb;
    required integer;
    completes boolean;
    is_additional boolean := false;
    primaries integer;
    person uuid;
    designated uuid;
    score_id uuid := gen_random_uuid();
    digest bytea := sha256(convert_to(request::text, 'UTF8'));
    code text := request->>'indicator_code';
    occurrence_key uuid := (request->>'occurrence_id')::uuid;
    now_at timestamptz;
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
    IF NOT FOUND THEN RETURN jsonb_build_object('refusal', 'unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'csrf_rejected', (request->>'membership_id')::uuid);
    END IF;
    IF actor.active_role <> 'Trainer' THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'forbidden', (request->>'membership_id')::uuid);
    END IF;
    INSERT INTO competency.read_context VALUES (pg_backend_pid(), txid_current(), actor.tenant_id)
        ON CONFLICT DO NOTHING;

    SELECT s.id, s.program_id, s.cohort_id, s.status, s.content_sha256, s.content INTO rubric
        FROM defs.skill_version s
        WHERE (s.tenant_id, s.id, s.kind) = (actor.tenant_id, (request->>'rubric_version_id')::uuid, 'rubrics')
        FOR SHARE;
    IF NOT FOUND THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'not_found', (request->>'membership_id')::uuid);
    END IF;
    SELECT m.roster_id, m.id, m.trainee_id, r.group_id INTO member
        FROM core.roster_membership m
        JOIN core.roster_version r ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
        WHERE (m.tenant_id, m.program_id, m.id)
                = (actor.tenant_id, rubric.program_id, (request->>'membership_id')::uuid)
          AND r.cohort_id = rubric.cohort_id AND r.frozen_at IS NOT NULL AND m.eligible;
    IF NOT competency.holds_duty(actor.tenant_id, actor.user_id, rubric.program_id, rubric.cohort_id,
            member.group_id, 'assessor')
       OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id, actor.session_id,
            rubric.program_id, rubric.cohort_id, member.group_id)) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'forbidden', (request->>'membership_id')::uuid);
    END IF;
    IF member.id IS NULL THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'not_found', (request->>'membership_id')::uuid);
    END IF;
    content := rubric.content;
    person := competency.person_of(actor.tenant_id, actor.user_id);
    IF person IS NULL THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'identity_unverified', (request->>'membership_id')::uuid);
    END IF;
    IF (content->'assessors'->>'exclude_cohort_trainer')::boolean
            AND competency.unbound_staff(actor.tenant_id, rubric.program_id, member.trainee_id, ARRAY['trainer']) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'identity_unverified',
            (request->>'membership_id')::uuid);
    END IF;
    IF ((content->'assessors'->>'exclude_cohort_trainer')::boolean
            AND competency.has_trained(actor.tenant_id, actor.user_id, rubric.program_id, member.trainee_id))
       OR EXISTS (SELECT 1 FROM competency.evidence_access e
            WHERE (e.tenant_id, e.person_id, e.trainee_id, e.skill_id)
                = (actor.tenant_id, person, member.trainee_id, (content->>'skill_version_id')::uuid))
       OR EXISTS (SELECT 1 FROM competency.decision d
            WHERE (d.tenant_id, d.decided_by_person, d.trainee_id, d.skill_id)
                = (actor.tenant_id, person, member.trainee_id, (content->>'skill_version_id')::uuid))
       -- One person, one account per evidence set.
       OR EXISTS (SELECT 1 FROM competency.assessor_score x
            WHERE (x.tenant_id, x.person_id, x.trainee_id, x.rubric_id, x.occurrence_id)
                = (actor.tenant_id, person, member.trainee_id, rubric.id, occurrence_key)
              AND x.assessor_id <> actor.user_id) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'separation_of_duties', (request->>'membership_id')::uuid);
    END IF;

    SELECT r.request_sha256, r.resource_id INTO previous FROM competency.receipt r
        WHERE (r.tenant_id, r.actor_id, r.operation, r.key)
            = (actor.tenant_id, actor.user_id, 'score', idempotency_key);
    IF FOUND THEN
        IF previous.request_sha256 <> digest THEN
            RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C',
                'idempotency_key_reused', (request->>'membership_id')::uuid);
        END IF;
        DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
        RETURN jsonb_build_object('replayed', true,
            'resource', competency.score_projection(actor.tenant_id, previous.resource_id));
    END IF;

    content := competency.usable_rubric(actor.tenant_id, rubric.id);
    now_at := clock_timestamp();
    SELECT s.content INTO occurrence FROM defs.skill_version s
        WHERE (s.tenant_id, s.id, s.kind, s.status)
            = (actor.tenant_id, occurrence_key, 'assessment-occurrences', 'approved')
        FOR SHARE;
    IF content IS NULL OR occurrence IS NULL
       OR occurrence->>'rubric_version_id' <> rubric.id::text
       OR occurrence->>'instrument_version_id' IS DISTINCT FROM request->>'instrument_version_id'
       OR content->>'instrument_version_id' IS DISTINCT FROM request->>'instrument_version_id'
       OR now_at NOT BETWEEN (occurrence->>'opens_at')::timestamptz AND (occurrence->>'closes_at')::timestamptz THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'conflict', (request->>'membership_id')::uuid);
    END IF;
    SELECT s INTO scale FROM jsonb_array_elements(content->'indicators') i
        JOIN jsonb_array_elements(content->'scales') s ON s->>'code' = i->>'scale'
        WHERE i->>'code' = code;
    IF scale IS NULL OR NOT competency.permitted(scale, request->'value') THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'invalid', (request->>'membership_id')::uuid);
    END IF;
    IF EXISTS (SELECT 1 FROM competency.assessor_score x
            WHERE (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id)
                = (actor.tenant_id, member.trainee_id, rubric.id, occurrence_key)
              AND (x.membership_id <> member.id OR (x.person_id = person AND x.indicator_code = code)))
       OR EXISTS (SELECT 1 FROM competency.decision d
            WHERE (d.tenant_id, d.trainee_id, d.rubric_id, d.occurrence_id)
                = (actor.tenant_id, member.trainee_id, rubric.id, occurrence_key)) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'conflict', (request->>'membership_id')::uuid);
    END IF;

    completes := NOT EXISTS (SELECT 1 FROM competency.assessor_slot s
            WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id, s.person_id)
                = (actor.tenant_id, member.trainee_id, rubric.id, occurrence_key, person))
        AND NOT EXISTS (SELECT 1 FROM jsonb_array_elements(content->'indicators') i
            WHERE (i->'evidence_required')::boolean AND i->>'code' <> code
              AND NOT EXISTS (SELECT 1 FROM competency.assessor_score x
                  WHERE (x.tenant_id, x.person_id, x.trainee_id, x.rubric_id, x.occurrence_id, x.indicator_code)
                      = (actor.tenant_id, person, member.trainee_id, rubric.id, occurrence_key, i->>'code')));
    IF completes THEN
        required := (content->'assessors'->>'required')::integer;
        IF content->'resolution'->>'method' = 'additional_assessor' THEN
            designated := (occurrence->>'additional_assessor_id')::uuid;
        END IF;
        SELECT count(*) INTO primaries FROM competency.assessor_slot s
            WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id)
                = (actor.tenant_id, member.trainee_id, rubric.id, occurrence_key) AND NOT s.additional;
        -- The additional assessor is the one the approved occurrence designated before any rating
        -- existed, in that role only, so a refusal never reveals whether there is a dispute.
        is_additional := coalesce(competency.person_of(actor.tenant_id, designated) = person, false);
        IF NOT is_additional AND primaries >= required THEN
            RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'conflict', (request->>'membership_id')::uuid);
        END IF;
    END IF;

    INSERT INTO competency.assessor_score VALUES (actor.tenant_id, score_id, rubric.program_id, rubric.cohort_id,
        member.roster_id, member.id, member.trainee_id, rubric.id, rubric.content_sha256,
        (content->>'skill_version_id')::uuid, (content->>'instrument_version_id')::uuid, occurrence_key, code,
        request->>'value', actor.user_id, person,
        competency.rubric_provenance(actor.tenant_id, rubric.id) = 'synthetic', now_at);
    IF completes THEN
        INSERT INTO competency.assessor_slot VALUES (actor.tenant_id, member.trainee_id, rubric.id, occurrence_key,
            actor.user_id, person, is_additional, now_at);
    END IF;
    INSERT INTO competency.receipt VALUES (actor.tenant_id, actor.user_id, 'score', idempotency_key, digest, score_id);
    PERFORM competency.audit(actor.tenant_id, actor.user_id, actor.active_role, 'assessment.assessor_scored',
        score_id, 'C', 'succeeded', NULL,
        competency.rubric_provenance(actor.tenant_id, rubric.id) = 'synthetic');
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    RETURN jsonb_build_object('replayed', false,
        'resource', competency.score_projection(actor.tenant_id, score_id));
END;
$$;

-- The Expert's read of all history for one trainee and skill. Assessors are ordinals only.
CREATE FUNCTION app.m10_read_scores(proof text, p_trainee uuid, p_rubric uuid)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    actor record;
    rubric record;
    skill uuid;
    required integer;
    person uuid;
    is_synthetic boolean;
    scores jsonb;
    assessments jsonb;
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    SELECT * INTO actor FROM int001_private.lock_session(proof, false, NULL);
    IF NOT FOUND THEN RETURN jsonb_build_object('refusal', 'unauthenticated'); END IF;
    IF actor.active_role <> 'ExpertApprover' THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'forbidden', p_trainee);
    END IF;
    INSERT INTO competency.read_context VALUES (pg_backend_pid(), txid_current(), actor.tenant_id)
        ON CONFLICT DO NOTHING;
    SELECT s.program_id, s.cohort_id, s.content INTO rubric FROM defs.skill_version s
        WHERE (s.tenant_id, s.id, s.kind) = (actor.tenant_id, p_rubric, 'rubrics') AND s.status <> 'draft';
    IF NOT FOUND THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'not_found', p_trainee);
    END IF;
    person := competency.person_of(actor.tenant_id, actor.user_id);
    IF person IS NULL THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'identity_unverified', p_trainee);
    END IF;
    IF competency.unbound_staff(actor.tenant_id, rubric.program_id, p_trainee, ARRAY['trainer','assessor']) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'identity_unverified',
            p_trainee);
    END IF;
    -- The grant must cover every group of this trainee in the cohort.
    IF EXISTS (SELECT 1 FROM core.staff_assignment a
            WHERE (a.tenant_id, a.program_id, a.cohort_id)
                = (actor.tenant_id, rubric.program_id, rubric.cohort_id)
              AND (a.user_id = actor.user_id OR competency.person_of(actor.tenant_id, a.user_id) = person)
              AND a.duty IN ('assessor', 'trainer'))
       OR NOT EXISTS (SELECT 1 FROM app.int001_current_grant(proof, NULL) g
            WHERE g.grant_type = 'approval_review' AND g.purpose_code = 'REVIEW_DECISION'
              AND g.program_id = rubric.program_id AND (g.cohort_id IS NULL OR g.cohort_id = rubric.cohort_id)
              AND (g.group_id IS NULL OR NOT EXISTS (
                    SELECT 1 FROM core.roster_membership m JOIN core.roster_version r
                        ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
                    WHERE (m.tenant_id, m.trainee_id, r.cohort_id)
                            = (actor.tenant_id, p_trainee, rubric.cohort_id)
                      AND r.group_id <> g.group_id))) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'forbidden', p_trainee);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.roster_membership m JOIN core.roster_version r
            ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
            WHERE (m.tenant_id, m.program_id, m.trainee_id, r.cohort_id)
                = (actor.tenant_id, rubric.program_id, p_trainee, rubric.cohort_id)
              AND r.frozen_at IS NOT NULL) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'not_found', p_trainee);
    END IF;
    skill := (rubric.content->>'skill_version_id')::uuid;

    WITH history AS (
        SELECT x.*, o.opens_at, o.approval_seq,
            dense_rank() OVER (ORDER BY x.person_id) AS ordinal,
            EXISTS (SELECT 1 FROM competency.assessor_slot s
                WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id, s.assessor_id)
                    = (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id, x.assessor_id)) AS complete,
            coalesce(x.rubric_id = p_rubric AND x.occurrence_id = competency.current_occurrence(
                actor.tenant_id, p_trainee, p_rubric,
                (rubric.content->'assessors'->>'required')::integer), false) AS latest
        FROM competency.assessor_score x
        JOIN competency.occurrence_order o
            ON (o.tenant_id, o.occurrence_id) = (x.tenant_id, x.occurrence_id)
        WHERE (x.tenant_id, x.trainee_id, x.skill_id) = (actor.tenant_id, p_trainee, skill)
    )
    SELECT coalesce(jsonb_agg(jsonb_build_object('id', h.id, 'occurrence_id', h.occurrence_id,
            'rubric_version_id', h.rubric_id, 'assessor', h.ordinal, 'indicator_code', h.indicator_code,
            'value', h.value, 'recorded_at', h.recorded_at, 'complete', h.complete,
            'current', h.complete AND h.latest)
            ORDER BY h.opens_at, h.approval_seq, h.ordinal, h.indicator_code), '[]')
        INTO scores FROM history h;

    SELECT coalesce(jsonb_agg(jsonb_build_object('occurrence_id', o.occurrence_id,
            'result', e.value->'result', 'state', e.value->'state', 'reasons', e.value->'reasons',
            'current', coalesce(o.occurrence_id = competency.current_occurrence(actor.tenant_id, p_trainee,
                p_rubric, (rubric.content->'assessors'->>'required')::integer), false))
            ORDER BY o.opens_at, o.approval_seq), '[]')
        INTO assessments
        FROM competency.occurrence_order o
        CROSS JOIN LATERAL (SELECT competency.evaluate_v1(rubric.content,
            competency.ratings(actor.tenant_id, p_trainee, p_rubric, o.occurrence_id)) AS value) e
        WHERE o.tenant_id = actor.tenant_id AND EXISTS (SELECT 1 FROM competency.assessor_score x
            WHERE (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id)
                = (actor.tenant_id, p_trainee, p_rubric, o.occurrence_id));

    is_synthetic := coalesce((SELECT bool_or(x.synthetic) FROM competency.assessor_score x
            WHERE (x.tenant_id, x.trainee_id, x.skill_id) = (actor.tenant_id, p_trainee, skill)),
        rubric.content->>'provenance' = 'synthetic');
    INSERT INTO competency.evidence_access (tenant_id, actor_id, person_id, trainee_id, skill_id, read_at)
        VALUES (actor.tenant_id, actor.user_id, person, p_trainee, skill, clock_timestamp());
    PERFORM competency.audit(actor.tenant_id, actor.user_id, actor.active_role, 'access.decision',
        p_trainee, 'R', 'permitted', NULL, is_synthetic);
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    RETURN jsonb_build_object('resource', jsonb_build_object('data', scores, 'assessments', assessments,
        'synthetic', is_synthetic,
        'needs_re_review', coalesce((SELECT bool_or(competency.needs_re_review(actor.tenant_id, d.id))
            FROM competency.decision d
            WHERE (d.tenant_id, d.trainee_id, d.skill_id) = (actor.tenant_id, p_trainee, skill)
              AND NOT EXISTS (SELECT 1 FROM competency.decision n
                    WHERE (n.tenant_id, n.supersedes_id) = (d.tenant_id, d.id))), false)));
END;
$$;

-- API-PP-03. The only path to a reviewed competency decision.
CREATE FUNCTION app.m10_decide(proof text, csrf text, idempotency_key text, request jsonb)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    actor record;
    rubric record;
    previous record;
    latest record;
    content jsonb;
    skill uuid;
    occurrence uuid;
    membership uuid;
    ratings jsonb;
    outcome jsonb;
    requested uuid[];
    held uuid[];
    trainee uuid := (request->>'trainee_in_program_id')::uuid;
    verdict text := request->>'decision';
    reason text := request->'reason'->>'code';
    note text := request->'reason'->>'note';
    person uuid;
    designated uuid;
    decision_id uuid := gen_random_uuid();
    digest bytea := sha256(convert_to(request::text, 'UTF8'));
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
    IF NOT FOUND THEN RETURN jsonb_build_object('refusal', 'unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'csrf_rejected', trainee);
    END IF;
    IF actor.active_role <> 'ExpertApprover' THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'forbidden', trainee);
    END IF;
    IF NOT actor.fresh_step_up THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'step_up_required', trainee);
    END IF;
    INSERT INTO competency.read_context VALUES (pg_backend_pid(), txid_current(), actor.tenant_id)
        ON CONFLICT DO NOTHING;
    SELECT s.id, s.program_id, s.cohort_id, s.content_sha256, s.content INTO rubric FROM defs.skill_version s
        WHERE (s.tenant_id, s.id, s.kind) = (actor.tenant_id, (request->>'rubric_version_id')::uuid, 'rubrics')
        FOR SHARE;
    IF NOT FOUND THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'not_found', trainee);
    END IF;
    IF NOT competency.holds_duty(actor.tenant_id, actor.user_id, rubric.program_id, rubric.cohort_id, NULL,
            'reviewer')
       OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id, actor.session_id,
            rubric.program_id, rubric.cohort_id, NULL)) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'forbidden', trainee);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.roster_membership m JOIN core.roster_version r
            ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
            WHERE (m.tenant_id, m.program_id, m.trainee_id, r.cohort_id)
                = (actor.tenant_id, rubric.program_id, trainee, rubric.cohort_id)
              AND r.frozen_at IS NOT NULL AND m.eligible) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'not_found', trainee);
    END IF;
    skill := (rubric.content->>'skill_version_id')::uuid;
    person := competency.person_of(actor.tenant_id, actor.user_id);
    IF person IS NULL THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'identity_unverified', trainee);
    END IF;
    IF competency.unbound_staff(actor.tenant_id, rubric.program_id, trainee, ARRAY['trainer','assessor']) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'identity_unverified',
            trainee);
    END IF;
    IF competency.has_trained(actor.tenant_id, actor.user_id, rubric.program_id, trainee)
       OR EXISTS (SELECT 1 FROM competency.assessor_score x
            WHERE (x.tenant_id, x.trainee_id, x.skill_id) = (actor.tenant_id, trainee, skill)
              AND (x.person_id = person OR x.assessor_id = actor.user_id)) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'separation_of_duties', trainee);
    END IF;

    SELECT r.request_sha256, r.resource_id INTO previous FROM competency.receipt r
        WHERE (r.tenant_id, r.actor_id, r.operation, r.key)
            = (actor.tenant_id, actor.user_id, 'decision', idempotency_key);
    IF FOUND THEN
        IF previous.request_sha256 <> digest THEN
            RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C',
                'idempotency_key_reused', trainee);
        END IF;
        outcome := competency.decision_projection(actor.tenant_id, previous.resource_id);
        DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
        RETURN jsonb_build_object('replayed', true, 'resource', outcome);
    END IF;

    IF request->>'skill_version_id' IS DISTINCT FROM skill::text
       OR NOT EXISTS (SELECT 1 FROM competency.reason_code c
            WHERE (c.status, c.code) = (verdict, reason) AND c.active)
       OR (note IS NOT NULL AND (char_length(note) NOT BETWEEN 1 AND 1000
            OR note !~ '[^[:space:]]' OR note ~ '[[:cntrl:]]')) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'invalid', trainee);
    END IF;
    content := competency.usable_rubric(actor.tenant_id, rubric.id);
    IF content IS NULL THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'conflict', trainee);
    END IF;
    occurrence := competency.current_occurrence(actor.tenant_id, trainee, rubric.id,
        (content->'assessors'->>'required')::integer);
    SELECT d.id, o.opens_at, o.approval_seq INTO latest FROM competency.decision d
        JOIN competency.occurrence_order o ON (o.tenant_id, o.occurrence_id) = (d.tenant_id, d.occurrence_id)
        WHERE (d.tenant_id, d.trainee_id, d.skill_id) = (actor.tenant_id, trainee, skill)
          AND NOT EXISTS (SELECT 1 FROM competency.decision n
                WHERE (n.tenant_id, n.supersedes_id) = (d.tenant_id, d.id));
    IF occurrence IS NULL THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'missing_evidence', trainee);
    END IF;
    IF (latest.id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM competency.occurrence_order o
            WHERE (o.tenant_id, o.occurrence_id) = (actor.tenant_id, occurrence)
              AND (o.opens_at, o.approval_seq) > (latest.opens_at, latest.approval_seq))) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'conflict', trainee);
    END IF;
    ratings := competency.ratings(actor.tenant_id, trainee, rubric.id, occurrence);
    outcome := competency.evaluate_v1(content, ratings);
    IF outcome->>'result' = 'blocked' OR (verdict = 'reviewed_met' AND outcome->>'result' <> 'eligible_met') THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', outcome->>'state', trainee);
    END IF;
    -- A recorded mandatory failure outside the complete set blocks approval; nobody can hide it.
    IF verdict = 'reviewed_met' AND EXISTS (SELECT 1 FROM competency.assessor_score x
            JOIN jsonb_array_elements(content->'indicators') i ON i->>'code' = x.indicator_code AND i ? 'pass'
            WHERE (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id)
                    = (actor.tenant_id, trainee, rubric.id, occurrence)
              AND NOT EXISTS (SELECT 1 FROM competency.assessor_slot s
                    WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id, s.assessor_id)
                        = (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id, x.assessor_id))
              AND NOT CASE WHEN i->'pass' ? 'at_least'
                    THEN x.value::numeric >= (i->'pass'->>'at_least')::numeric
                    ELSE i->'pass'->'one_of' ? x.value END) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'demonstrated_failure',
            trainee);
    END IF;
    IF (verdict = 'reviewed_not_met' AND outcome->>'result' = 'eligible_met')
            <> (reason = 'competency_judgement_not_met') THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'invalid', trainee);
    END IF;
    SELECT array_agg(DISTINCT v::uuid ORDER BY v::uuid) INTO requested
        FROM jsonb_array_elements_text(request->'assessor_score_ids') v;
    SELECT array_agg(x.id ORDER BY x.id), (array_agg(x.membership_id))[1] INTO held, membership
        FROM competency.assessor_score x
        JOIN competency.assessor_slot s
            ON (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id, s.assessor_id)
             = (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id, x.assessor_id)
        WHERE (x.tenant_id, x.trainee_id, x.rubric_id, x.occurrence_id)
            = (actor.tenant_id, trainee, rubric.id, occurrence);
    IF requested IS DISTINCT FROM held
       OR jsonb_array_length(request->'assessor_score_ids') <> cardinality(held) THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'C', 'conflict', trainee);
    END IF;

    INSERT INTO competency.decision VALUES (actor.tenant_id, decision_id, rubric.program_id, rubric.cohort_id,
        membership, trainee, skill, rubric.id, rubric.content_sha256, content, occurrence, latest.id, verdict,
        reason, outcome, ratings, encode(sha256(convert_to(ratings::text, 'UTF8')), 'hex'), actor.user_id, person,
        clock_timestamp(), competency.rubric_provenance(actor.tenant_id, rubric.id) = 'synthetic');
    INSERT INTO competency.decision_score
        SELECT actor.tenant_id, decision_id, x.id, x.trainee_id, x.rubric_id, x.occurrence_id, x.membership_id,
            x.synthetic
        FROM competency.assessor_score x WHERE x.tenant_id = actor.tenant_id AND x.id = ANY (held);
    SELECT s.person_id INTO designated FROM competency.assessor_slot s
        WHERE (s.tenant_id, s.trainee_id, s.rubric_id, s.occurrence_id)
            = (actor.tenant_id, trainee, rubric.id, occurrence) AND s.additional;
    IF designated IS NOT NULL AND jsonb_array_length(outcome->'disputed') + (
            SELECT count(DISTINCT r->'met')::integer - 1 FROM jsonb_array_elements(outcome->'assessors') r) > 0 THEN
        INSERT INTO competency.resolution VALUES (actor.tenant_id, decision_id, 'additional_assessor',
            outcome->'disputed', designated, occurrence);
    END IF;
    IF note IS NOT NULL THEN
        INSERT INTO competency.justification VALUES (actor.tenant_id, decision_id, note);
    END IF;
    INSERT INTO competency.receipt
        VALUES (actor.tenant_id, actor.user_id, 'decision', idempotency_key, digest, decision_id);
    PERFORM competency.audit(actor.tenant_id, actor.user_id, actor.active_role, 'competency.decided',
        decision_id, 'C', 'succeeded', reason,
        competency.rubric_provenance(actor.tenant_id, rubric.id) = 'synthetic');
    outcome := competency.decision_projection(actor.tenant_id, decision_id);
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    RETURN jsonb_build_object('replayed', false, 'resource', outcome);
END;
$$;

-- API-PP-04. Expert with a current reviewer duty, or M&E with a quality grant.
CREATE FUNCTION app.m10_read_decision(proof text, p_decision uuid)
RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    actor record;
    found_decision record;
    permitted boolean := false;
    projection jsonb;
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    SELECT * INTO actor FROM int001_private.lock_session(proof, false, NULL);
    IF NOT FOUND THEN RETURN jsonb_build_object('refusal', 'unauthenticated'); END IF;
    IF actor.active_role NOT IN ('ExpertApprover', 'MEOfficer') THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'forbidden', p_decision);
    END IF;
    SELECT d.program_id, d.cohort_id, d.trainee_id INTO found_decision FROM competency.decision d
        WHERE (d.tenant_id, d.id) = (actor.tenant_id, p_decision);
    IF NOT FOUND THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'not_found', p_decision);
    END IF;
    INSERT INTO competency.read_context VALUES (pg_backend_pid(), txid_current(), actor.tenant_id)
        ON CONFLICT DO NOTHING;
    IF actor.active_role = 'ExpertApprover' THEN
        permitted := competency.holds_duty(actor.tenant_id, actor.user_id, found_decision.program_id,
                found_decision.cohort_id, NULL, 'reviewer')
            AND EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id, actor.session_id,
                found_decision.program_id, found_decision.cohort_id, NULL))
            AND EXISTS (SELECT 1 FROM app.int001_current_grant(proof, NULL) g
                WHERE g.grant_type = 'approval_review' AND g.purpose_code = 'REVIEW_DECISION'
                  AND g.program_id = found_decision.program_id
                  AND (g.cohort_id IS NULL OR g.cohort_id = found_decision.cohort_id)
                  AND (g.group_id IS NULL OR NOT EXISTS (
                        SELECT 1 FROM core.roster_membership m JOIN core.roster_version r
                            ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
                        WHERE (m.tenant_id, m.trainee_id, r.cohort_id)
                                = (actor.tenant_id, found_decision.trainee_id, found_decision.cohort_id)
                          AND r.group_id <> g.group_id)));
    ELSE
        permitted := EXISTS (SELECT 1 FROM app.int001_current_grant(proof, NULL) g
            WHERE g.grant_type = 'individual_quality' AND g.purpose_code = 'QUALITY_ASSURANCE'
              AND g.program_id = found_decision.program_id AND g.group_id IS NULL
              AND (g.cohort_id IS NULL OR g.cohort_id = found_decision.cohort_id));
    END IF;
    IF NOT permitted THEN
        RETURN competency.refuse(actor.tenant_id, actor.user_id, actor.active_role, 'R', 'forbidden', p_decision);
    END IF;
    projection := competency.decision_projection(actor.tenant_id, p_decision);
    PERFORM competency.audit(actor.tenant_id, actor.user_id, actor.active_role, 'access.decision',
        p_decision, 'R', 'permitted', NULL, (projection->>'synthetic')::boolean);
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    RETURN jsonb_build_object('resource', projection);
END;
$$;

REVOKE ALL ON ALL TABLES IN SCHEMA competency FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA competency FROM PUBLIC;
REVOKE ALL ON FUNCTION app.m10_record_score(text, text, text, jsonb), app.m10_read_scores(text, uuid, uuid),
    app.m10_decide(text, text, text, jsonb), app.m10_read_decision(text, uuid),
    app.m04_occurrence_approvable(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m10_record_score(text, text, text, jsonb), app.m10_read_scores(text, uuid, uuid),
    app.m10_decide(text, text, text, jsonb), app.m10_read_decision(text, uuid),
    app.m04_occurrence_approvable(uuid) TO qisha_app;
RESET ROLE;
