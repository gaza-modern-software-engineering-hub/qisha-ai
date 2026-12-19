-- S2-BL-006 recommendation rule catalog and deterministic drafts.
-- Disposable L2 only. Approved rules are immutable; approver differs
-- from drafter; drafts are deterministic by draft_sha256 uniqueness.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS decision AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE decision.recommendation_rule_version (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    rule_code text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    content jsonb NOT NULL,
    state text NOT NULL DEFAULT 'draft'
        CHECK (state IN ('draft', 'approved')),
    drafter_id uuid NOT NULL,
    approver_id uuid,
    content_sha256 text CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, rule_code, version),
    CHECK (state <> 'approved' OR (approver_id IS NOT NULL
           AND approver_id <> drafter_id
           AND content_sha256 IS NOT NULL)),
    CHECK (content->>'metric' IN ('improvement_pp', 'improvement_raw',
           'pair_coverage_pct', 'evidence_coverage_pct',
           'attainment_pct', 'mean_gap_pp')),
    CHECK (content->>'operator' IN ('lt', 'lte', 'gt', 'gte')),
    CHECK (content->>'output_type' IN ('training_action',
           'evidence_request', 'abstain')),
    CHECK (lower(content->>'template_en') !~
           '(caus|certif|qualif|predict|guarantee|female|male|gender)')
);
CREATE TABLE decision.recommendation (
    tenant_id uuid NOT NULL,
    id text NOT NULL,
    cohort_id text NOT NULL,
    rule_id uuid NOT NULL,
    run_id text NOT NULL,
    draft_sha256 text NOT NULL CHECK (draft_sha256 ~ '^[a-f0-9]{64}$'),
    evidence jsonb NOT NULL,
    feedback_evidence text CHECK (feedback_evidence IN
        ('linked', 'no_feedback_evidence')),
    state text NOT NULL DEFAULT 'draft'
        CHECK (state IN ('draft', 'pending_review', 'abstained',
                         'evidence_request')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, draft_sha256),
    FOREIGN KEY (tenant_id, rule_id)
        REFERENCES decision.recommendation_rule_version
);
CREATE TABLE decision.recommendation_evidence (
    tenant_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN
        ('theme_aggregate', 'no_feedback_evidence')),
    theme_code text,
    taxonomy_version text,
    PRIMARY KEY (tenant_id, recommendation_id, kind),
    FOREIGN KEY (tenant_id, recommendation_id)
        REFERENCES decision.recommendation,
    CHECK (kind <> 'theme_aggregate'
           OR (theme_code IS NOT NULL
               AND taxonomy_version IS NOT NULL))
);
CREATE TABLE decision.recommendation_audit_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    action text NOT NULL CHECK (action IN
        ('definition.drafted', 'definition.approved',
         'rec.generated', 'rec.abstained', 'rec.evidence_linked')),
    actor_id uuid NOT NULL,
    recommendation_id text,
    rule_id uuid,
    outcome text NOT NULL CHECK (outcome IN ('succeeded', 'denied')),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id)
        REFERENCES decision.recommendation,
    FOREIGN KEY (tenant_id, rule_id)
        REFERENCES decision.recommendation_rule_version,
    CHECK (action NOT IN ('definition.drafted',
           'definition.approved') OR outcome <> 'succeeded'
           OR rule_id IS NOT NULL),
    CHECK (action NOT IN ('rec.generated', 'rec.evidence_linked')
           OR outcome <> 'succeeded'
           OR recommendation_id IS NOT NULL)
);
CREATE FUNCTION decision.guard_approved_rule() RETURNS trigger
LANGUAGE plpgsql SET search_path = decision, pg_temp AS $$
BEGIN
    IF OLD.state = 'approved' THEN
        RAISE EXCEPTION 'approved rule version is immutable'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER recommendation_rule_immutable
    BEFORE UPDATE OR DELETE ON decision.recommendation_rule_version
    FOR EACH ROW EXECUTE FUNCTION decision.guard_approved_rule();
ALTER TABLE decision.recommendation_rule_version
    ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_rule_version
    FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_evidence
    ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_evidence
    FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_audit_event
    ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_audit_event
    FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.recommendation_rule_version
    TO qisha_app USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.recommendation TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.recommendation_evidence TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.recommendation_audit_event
    TO qisha_app USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_read ON decision.recommendation_rule_version
    TO qisha_f05_03_owner USING (true);
CREATE POLICY owner_read ON decision.recommendation
    TO qisha_f05_03_owner USING (true);
CREATE POLICY owner_read ON decision.recommendation_evidence
    TO qisha_f05_03_owner USING (true);
CREATE POLICY owner_read ON decision.recommendation_audit_event
    TO qisha_f05_03_owner USING (true);
CREATE FUNCTION decision.guard_recommendation() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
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
        IF NOT (NEW.evidence ?& ARRAY['metric', 'observed',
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
CREATE TRIGGER recommendation_guard
    BEFORE INSERT OR UPDATE ON decision.recommendation
    FOR EACH ROW EXECUTE FUNCTION decision.guard_recommendation();
CREATE FUNCTION decision.guard_rule_insert() RETURNS trigger
LANGUAGE plpgsql SET search_path = decision, pg_temp AS $$
BEGIN
    IF TG_OP = 'INSERT' AND NEW.state <> 'draft' THEN
        RAISE EXCEPTION 'rules start as draft'
            USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.drafter_id <> OLD.drafter_id THEN
        RAISE EXCEPTION 'drafter is immutable'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER recommendation_rule_guard
    BEFORE INSERT OR UPDATE ON decision.recommendation_rule_version
    FOR EACH ROW EXECUTE FUNCTION decision.guard_rule_insert();
CREATE TABLE decision.recommendation_command (
    tenant_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    idempotency_key text NOT NULL,
    request jsonb NOT NULL,
    PRIMARY KEY (tenant_id, actor_id, idempotency_key)
);
ALTER TABLE decision.recommendation_command
    ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_command
    FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.recommendation_command TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_read ON decision.recommendation_command
    TO qisha_f05_03_owner USING (true);
GRANT SELECT, INSERT ON decision.recommendation_command TO qisha_app;
GRANT USAGE ON SCHEMA decision TO qisha_app;
GRANT SELECT, INSERT, UPDATE ON decision.recommendation_rule_version,
    decision.recommendation TO qisha_app;
GRANT SELECT, INSERT ON decision.recommendation_evidence TO qisha_app;
GRANT INSERT ON decision.recommendation_audit_event TO qisha_app;
