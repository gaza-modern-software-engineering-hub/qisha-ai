-- S2-BL-008 independent review, COI, escalation, re-review.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
ALTER TABLE decision.recommendation
    DROP CONSTRAINT recommendation_state_check;
ALTER TABLE decision.recommendation
    ADD CONSTRAINT recommendation_state_check CHECK (state IN
        ('draft', 'pending_review', 'pending_reviewer', 'accepted',
         'modified', 'rejected', 'abstained', 'evidence_request',
         'needs_re_review'));
CREATE TABLE decision.review (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    reviewer_id uuid NOT NULL,
    rule_drafted_by uuid NOT NULL,
    generation_requested_by uuid NOT NULL,
    cohort_trainer_id uuid,
    decision text NOT NULL CHECK (decision IN
        ('accept', 'modify', 'reject')),
    reason_ref text NOT NULL CHECK (reason_ref ~ '^[a-f0-9]{64}$'),
    draft_sha256 text NOT NULL CHECK (draft_sha256 ~ '^[a-f0-9]{64}$'),
    coi_result text NOT NULL CHECK (coi_result = 'clear'),
    decided_at timestamptz NOT NULL DEFAULT now(),
    review_cycle integer NOT NULL DEFAULT 1 CHECK (review_cycle >= 1),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id)
        REFERENCES decision.recommendation,
    CHECK (reviewer_id <> rule_drafted_by),
    CHECK (reviewer_id <> generation_requested_by),
    CHECK (cohort_trainer_id IS NULL
           OR reviewer_id <> cohort_trainer_id)
);
CREATE TABLE decision.escalation (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    reason_code text NOT NULL CHECK (reason_code IN
        ('reviewer_disagreement', 'limited_evidence_publication',
         'no_eligible_reviewer')),
    state text NOT NULL CHECK (state IN
        ('open', 'pending_reviewer', 'assigned')),
    raised_by uuid NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id)
        REFERENCES decision.recommendation
);
ALTER TABLE decision.review ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.review FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.escalation ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.escalation FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.review TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.escalation TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_read ON decision.review
    TO qisha_f05_03_owner USING (true);
CREATE POLICY owner_read ON decision.escalation
    TO qisha_f05_03_owner USING (true);
GRANT SELECT, INSERT ON decision.review TO qisha_app;
GRANT SELECT, INSERT, UPDATE ON decision.escalation TO qisha_app;

CREATE TABLE decision.review_reason (
    tenant_id uuid NOT NULL,
    review_id uuid NOT NULL,
    reason_text text NOT NULL,
    modified_text text,
    PRIMARY KEY (tenant_id, review_id),
    FOREIGN KEY (tenant_id, review_id) REFERENCES decision.review
);
ALTER TABLE decision.review_reason ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.review_reason FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.review_reason TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_read ON decision.review_reason
    TO qisha_f05_03_owner USING (true);
GRANT SELECT, INSERT ON decision.review_reason TO qisha_app;
ALTER TABLE decision.recommendation
    ADD COLUMN assigned_reviewer_id uuid,
    ADD COLUMN generated_by uuid,
    ADD COLUMN review_cycle integer NOT NULL DEFAULT 1
        CHECK (review_cycle >= 1);
CREATE OR REPLACE FUNCTION decision.guard_recommendation()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.review_cycle <> 1 THEN
            RAISE EXCEPTION 'initial review cycle must be 1'
                USING ERRCODE = '42501';
        END IF;
        IF NEW.state NOT IN ('draft', 'abstained',
                             'evidence_request') THEN
            RAISE EXCEPTION 'insert state not permitted'
                USING ERRCODE = '42501';
        END IF;
        IF NOT EXISTS (SELECT 1
                       FROM decision.recommendation_rule_version r
                       WHERE r.tenant_id = NEW.tenant_id
                         AND r.id = NEW.rule_id
                         AND r.state = 'approved') THEN
            RAISE EXCEPTION 'recommendation requires approved rule'
                USING ERRCODE = '42501';
        END IF;
        IF NEW.state <> 'abstained' AND NOT
           (NEW.evidence ?& ARRAY['metric', 'observed',
                'denominator', 'coverage_pct', 'instrument_version',
                'rule_version', 'period', 'limitations',
                'claim_type', 'run_id']) THEN
            RAISE EXCEPTION 'evidence incomplete'
                USING ERRCODE = '23514';
        END IF;
        IF NEW.feedback_evidence = 'linked' THEN
            RAISE EXCEPTION 'linked requires evidence row'
                USING ERRCODE = '42501';
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.evidence <> OLD.evidence
       OR NEW.draft_sha256 <> OLD.draft_sha256
       OR NEW.rule_id <> OLD.rule_id
       OR NEW.cohort_id <> OLD.cohort_id
       OR NEW.run_id <> OLD.run_id THEN
        RAISE EXCEPTION 'draft is immutable' USING ERRCODE = '42501';
    END IF;
    IF NEW.state <> OLD.state AND NOT (
        (OLD.state = 'draft' AND NEW.state IN
            ('pending_review', 'pending_reviewer'))
        OR (OLD.state = 'pending_reviewer'
            AND NEW.state = 'pending_review')
        OR (OLD.state = 'pending_review' AND NEW.state IN
            ('accepted', 'modified', 'rejected'))
        OR (OLD.state IN ('accepted', 'modified', 'rejected')
            AND NEW.state = 'needs_re_review')
        OR (OLD.state = 'needs_re_review'
            AND NEW.state = 'pending_review')) THEN
        RAISE EXCEPTION 'state transition not permitted'
            USING ERRCODE = '42501';
    END IF;
    IF (NEW.state = 'needs_re_review'
        AND OLD.state <> 'needs_re_review'
        AND NEW.review_cycle <> OLD.review_cycle + 1)
       OR (NOT (NEW.state = 'needs_re_review'
                AND OLD.state <> 'needs_re_review')
           AND NEW.review_cycle <> OLD.review_cycle) THEN
        RAISE EXCEPTION 'review cycle must advance on re-review'
            USING ERRCODE = '42501';
    END IF;
    IF NEW.state IN ('accepted', 'modified', 'rejected')
       AND OLD.state = 'pending_review'
       AND NOT EXISTS (SELECT 1 FROM decision.review r
                       WHERE r.tenant_id = NEW.tenant_id
                         AND r.recommendation_id = NEW.id
                         AND r.reviewer_id =
                             NEW.assigned_reviewer_id
                         AND r.draft_sha256 = NEW.draft_sha256
                         AND r.review_cycle = NEW.review_cycle
                         AND r.decision = CASE NEW.state
                             WHEN 'accepted' THEN 'accept'
                             WHEN 'modified' THEN 'modify'
                             ELSE 'reject' END) THEN
        RAISE EXCEPTION 'decision requires human review row'
            USING ERRCODE = '42501';
    END IF;
    IF NEW.feedback_evidence = 'linked'
       AND OLD.feedback_evidence IS DISTINCT FROM 'linked'
       AND NOT EXISTS (SELECT 1
                       FROM decision.recommendation_evidence e
                       WHERE e.tenant_id = NEW.tenant_id
                         AND e.recommendation_id = NEW.id
                         AND e.kind = 'theme_aggregate') THEN
        RAISE EXCEPTION 'linked requires evidence row'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION decision.guard_review_insert()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
DECLARE rec decision.recommendation%ROWTYPE;
BEGIN
    SELECT * INTO rec FROM decision.recommendation
     WHERE tenant_id = NEW.tenant_id
       AND id = NEW.recommendation_id;
    IF NOT FOUND OR rec.state <> 'pending_review'
       OR NEW.review_cycle <> rec.review_cycle
       OR NEW.reviewer_id IS DISTINCT FROM
          rec.assigned_reviewer_id
       OR NEW.draft_sha256 <> rec.draft_sha256 THEN
        RAISE EXCEPTION
            'review must belong to the current pending cycle'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_review_insert
    BEFORE INSERT ON decision.review
    FOR EACH ROW EXECUTE FUNCTION decision.guard_review_insert();

CREATE UNIQUE INDEX review_one_decision_per_cycle
    ON decision.review (tenant_id, recommendation_id, review_cycle);
