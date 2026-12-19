-- S2-BL-007 abstention status events and safe reason projection.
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
    ADD COLUMN reason_code text CHECK (reason_code IN
        ('insufficient_coverage', 'no_approved_target',
         'conflicting_evidence', 'non_equivalent_instrument',
         'evidence_unavailable', 'evidence_incomplete', 'no_match',
         'rule_abstain', 'evidence_requested', 'exception_applies')),
    ADD CONSTRAINT recommendation_abstention_reason CHECK
        (state <> 'abstained' OR reason_code IS NOT NULL),
    ADD CONSTRAINT recommendation_abstention_no_hidden CHECK
        (state <> 'abstained'
         OR NOT (evidence ? 'observed' OR evidence ? 'threshold'));
CREATE TABLE decision.recommendation_status_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    from_state text CHECK (from_state IN
        ('draft', 'pending_review', 'abstained',
         'evidence_request')),
    to_state text NOT NULL CHECK (to_state IN
        ('draft', 'pending_review', 'abstained',
         'evidence_request')),
    reason_code text CHECK (reason_code IN
        ('insufficient_coverage', 'no_approved_target',
         'conflicting_evidence', 'non_equivalent_instrument',
         'evidence_unavailable', 'evidence_incomplete', 'no_match',
         'rule_abstain', 'evidence_requested',
         'exception_applies')),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id)
        REFERENCES decision.recommendation
);
ALTER TABLE decision.recommendation_status_event
    ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_status_event
    FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.recommendation_status_event
    TO qisha_app USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_read ON decision.recommendation_status_event
    TO qisha_f05_03_owner USING (true);
GRANT SELECT, INSERT ON decision.recommendation_status_event
    TO qisha_app;
CREATE OR REPLACE FUNCTION decision.guard_recommendation()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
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
       OR NEW.state <> OLD.state
       OR NEW.run_id <> OLD.run_id THEN
        RAISE EXCEPTION 'draft is immutable' USING ERRCODE = '42501';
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

ALTER TABLE decision.recommendation_rule_version
    ADD CONSTRAINT recommendation_rule_no_blame CHECK
        (lower(content->>'template_en') !~
         '(blame|fault|negligen|lazy|punish|responsible for|due to|incompeten|hurt)'
         AND content->>'template_ar' !~
         '(لوم|تقصير|إهمال|عقاب|مسؤول|ضعف|أدى إلى)');
