-- S2-BL-010 single follow-up and loop events. Disposable only.
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
CREATE TABLE decision.follow_up (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    action_id uuid NOT NULL,
    metric_code text NOT NULL
        CHECK (metric_code IN ('improvement', 'gap', 'coverage')),
    baseline_run_id text NOT NULL,
    window_start date NOT NULL,
    window_end date NOT NULL CHECK (window_end >= window_start),
    outcome_run_id text,
    absence_reason_code text CHECK (absence_reason_code IN
        ('no_measurement', 'cohort_unavailable',
         'instrument_unavailable')),
    label text CHECK (label IN
        ('descriptive', 'inconclusive', 'no_data')),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, action_id, metric_code),
    FOREIGN KEY (tenant_id, action_id)
        REFERENCES decision.corrective_action (tenant_id, id),
    CHECK ((outcome_run_id IS NULL)
           <> (absence_reason_code IS NULL)
           OR (outcome_run_id IS NULL
               AND absence_reason_code IS NULL)),
    CHECK ((label IS NULL) = (outcome_run_id IS NULL
           AND absence_reason_code IS NULL)),
    CHECK (label <> 'no_data' OR absence_reason_code IS NOT NULL)
);
ALTER TABLE decision.follow_up ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.follow_up FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.follow_up TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_all ON decision.follow_up
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON decision.follow_up TO qisha_app;
GRANT UPDATE (outcome_run_id, absence_reason_code, label, version)
    ON decision.follow_up TO qisha_app;

CREATE TABLE decision.decision_loop_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    event text NOT NULL CHECK (event IN ('close', 'reopen')),
    reason_ref text NOT NULL CHECK (reason_ref ~ '^[a-f0-9]{64}$'),
    review_cycle integer NOT NULL CHECK (review_cycle >= 1),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id)
        REFERENCES decision.recommendation (tenant_id, id)
);
ALTER TABLE decision.decision_loop_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.decision_loop_event FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.decision_loop_event TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_all ON decision.decision_loop_event
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON decision.decision_loop_event TO qisha_app;
RESET ROLE;

SET ROLE qisha_f05_03_owner;
ALTER TABLE decision.recommendation
    DROP CONSTRAINT recommendation_state_check;
ALTER TABLE decision.recommendation
    ADD CONSTRAINT recommendation_state_check CHECK (state IN
        ('draft', 'pending_review', 'pending_reviewer', 'accepted',
         'modified', 'rejected', 'abstained', 'evidence_request',
         'needs_re_review', 'closed'));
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
            AND NEW.state IN ('needs_re_review', 'closed'))
        OR (OLD.state = 'closed'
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
    IF NEW.state = 'closed' AND OLD.state <> 'closed'
       AND NOT EXISTS (SELECT 1 FROM decision.decision_loop_event e
                       WHERE e.tenant_id = NEW.tenant_id
                         AND e.recommendation_id = NEW.id
                         AND e.event = 'close'
                         AND e.review_cycle = NEW.review_cycle) THEN
        RAISE EXCEPTION 'close requires loop event'
            USING ERRCODE = '42501';
    END IF;
    IF OLD.state = 'closed' AND NEW.state = 'needs_re_review'
       AND NOT EXISTS (SELECT 1 FROM decision.decision_loop_event e
                       WHERE e.tenant_id = NEW.tenant_id
                         AND e.recommendation_id = NEW.id
                         AND e.event = 'reopen'
                         AND e.review_cycle = NEW.review_cycle) THEN
        RAISE EXCEPTION 'reopen requires loop event'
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
RESET ROLE;
SET ROLE qisha_f05_03_owner;
CREATE OR REPLACE FUNCTION decision.guard_loop_event_insert()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
DECLARE rec decision.recommendation%ROWTYPE;
BEGIN
    SELECT * INTO rec FROM decision.recommendation
     WHERE tenant_id = NEW.tenant_id
       AND id = NEW.recommendation_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'loop event requires recommendation'
            USING ERRCODE = '42501';
    END IF;
    IF NEW.event = 'close' AND NOT (
            rec.state IN ('accepted', 'modified', 'rejected')
            AND NEW.review_cycle = rec.review_cycle) THEN
        RAISE EXCEPTION 'close requires decided current cycle'
            USING ERRCODE = '42501';
    END IF;
    IF NEW.event = 'reopen' AND NOT (
            rec.state = 'closed'
            AND NEW.review_cycle = rec.review_cycle + 1) THEN
        RAISE EXCEPTION 'reopen requires closed state'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_loop_event_insert
    BEFORE INSERT ON decision.decision_loop_event
    FOR EACH ROW EXECUTE FUNCTION decision.guard_loop_event_insert();

CREATE OR REPLACE FUNCTION decision.guard_follow_up()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
DECLARE act decision.corrective_action%ROWTYPE;
BEGIN
    SELECT * INTO act FROM decision.corrective_action
     WHERE tenant_id = NEW.tenant_id AND id = NEW.action_id;
    IF TG_OP = 'INSERT' THEN
        IF NEW.label IS NOT NULL OR NEW.outcome_run_id IS NOT NULL
           OR NEW.absence_reason_code IS NOT NULL
           OR NEW.version <> 1 OR NEW.metric_code <> act.metric_code
           OR act.archived
           OR NEW.window_start <= (now() AT TIME ZONE 'UTC')::date THEN
            RAISE EXCEPTION 'follow-up must start unrecorded'
                USING ERRCODE = '42501';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.label IS NOT NULL OR NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'outcome recorded once, version +1'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_follow_up
    BEFORE INSERT OR UPDATE ON decision.follow_up
    FOR EACH ROW EXECUTE FUNCTION decision.guard_follow_up();
RESET ROLE;
SET ROLE qisha_f05_03_owner;
ALTER TABLE decision.follow_up ADD CONSTRAINT follow_up_label_pairing
    CHECK ((absence_reason_code IS NULL
            AND label IN ('descriptive', 'inconclusive'))
           OR (outcome_run_id IS NULL AND label = 'no_data')
           OR label IS NULL);
CREATE UNIQUE INDEX loop_event_once
    ON decision.decision_loop_event
    (tenant_id, recommendation_id, event, review_cycle);
RESET ROLE;
