-- S2-BL-007 private abstention and status history for the disposable L2 profile.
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
    ADD COLUMN reason_code text,
    ADD CONSTRAINT recommendation_abstention_reason CHECK (
        (state = 'abstained' AND reason_code IS NOT NULL AND reason_code IN (
            'insufficient_coverage', 'no_approved_target', 'conflicting_evidence',
            'non_equivalent_instrument', 'evidence_unavailable', 'evidence_incomplete',
            'no_match', 'rule_abstain', 'evidence_requested', 'exception_applies'
        )) OR (state <> 'abstained' AND reason_code IS NULL)
    ) NOT VALID;

-- Keep the accepted 018 draft-evidence expression verbatim for other states.
DO $$
DECLARE
    draft_check name;
    draft_expression text;
BEGIN
    SELECT conname, pg_get_expr(conbin, conrelid) INTO STRICT draft_check, draft_expression
    FROM pg_constraint
    WHERE conrelid = 'decision.recommendation'::regclass AND contype = 'c'
      AND pg_get_expr(conbin, conrelid) LIKE '%jsonb_typeof(evidence)%'
      AND pg_get_expr(conbin, conrelid) LIKE '%observed%';

    EXECUTE format('ALTER TABLE decision.recommendation DROP CONSTRAINT %I', draft_check);
    EXECUTE format($sql$
        ALTER TABLE decision.recommendation ADD CONSTRAINT recommendation_evidence_shape CHECK (
            CASE WHEN state = 'abstained' AND reason_code IS NOT NULL THEN (
                jsonb_typeof(evidence) = 'object'
                AND evidence ?& ARRAY['run_id', 'manifest_sha256', 'rule_version_id',
                    'rule_version', 'rule_content_sha256', 'claim_type']
                AND evidence - ARRAY['run_id', 'manifest_sha256', 'rule_version_id',
                    'rule_version', 'rule_content_sha256', 'claim_type'] = '{}'::jsonb
                AND evidence->>'run_id' = run_id::text
                AND evidence->>'rule_version_id' IN (rule_id::text, replace(rule_id::text, '-', ''))
                AND jsonb_typeof(evidence->'rule_version') = 'number'
                AND evidence->>'rule_content_sha256' ~ '^[a-f0-9]{64}$'
                AND evidence->>'manifest_sha256' ~ '^[a-f0-9]{64}$'
                AND evidence->>'claim_type' = 'descriptive'
                AND version = 1
            ) IS TRUE
            ELSE (%s)
            END
        )
    $sql$, draft_expression);
END $$;

-- Preserve prior immutable versions and require exact reviewed bilingual
-- reference text for new or newly approved rules.
CREATE FUNCTION decision.reference_wording(rule_content jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT ((rule_content->>'template_en' COLLATE "C", rule_content->>'template_ar' COLLATE "C") IN (
        ('Consider additional practice sessions.', 'يُنصح بجلسات تدريب إضافية.'),
        ('Consider "practice".', 'تدريب')
    )) IS TRUE
$$;

ALTER TABLE decision.recommendation_rule_version
    ADD CONSTRAINT recommendation_reference_wording
    CHECK (decision.reference_wording(content)) NOT VALID;

CREATE UNIQUE INDEX recommendation_one_abstention
    ON decision.recommendation (tenant_id, run_id, rule_id)
    WHERE state = 'abstained' AND reason_code IS NOT NULL;

ALTER TABLE decision.recommendation ADD CONSTRAINT recommendation_status_identity
    UNIQUE (tenant_id, id, state, reason_code);

CREATE TABLE decision.recommendation_status_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    to_state text NOT NULL CHECK (to_state = 'abstained'),
    reason_code text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, recommendation_id),
    FOREIGN KEY (tenant_id, recommendation_id, to_state, reason_code)
        REFERENCES decision.recommendation (tenant_id, id, state, reason_code)
);

ALTER TABLE decision.recommendation_status_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.recommendation_status_event FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON decision.recommendation_status_event TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());

CREATE FUNCTION decision.record_initial_abstention() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.reason_code IS NOT NULL THEN
        INSERT INTO decision.recommendation_status_event (
            tenant_id, recommendation_id, to_state, reason_code
        ) VALUES (NEW.tenant_id, NEW.id, NEW.state, NEW.reason_code);
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER recommendation_abstention_event
    AFTER INSERT ON decision.recommendation
    FOR EACH ROW WHEN (NEW.state = 'abstained')
    EXECUTE FUNCTION decision.record_initial_abstention();

CREATE TRIGGER recommendation_status_event_immutable
    BEFORE UPDATE OR DELETE ON decision.recommendation_status_event
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();

CREATE FUNCTION decision.guard_abstained_evidence_link() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM decision.recommendation AS r
        WHERE (r.tenant_id, r.id) = (NEW.tenant_id, NEW.recommendation_id)
          AND r.state = 'abstained'
    ) THEN
        RAISE EXCEPTION 'abstained recommendations cannot receive evidence'
            USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER recommendation_abstained_evidence_guard
    BEFORE INSERT ON decision.recommendation_evidence
    FOR EACH ROW EXECUTE FUNCTION decision.guard_abstained_evidence_link();

REVOKE ALL ON TABLE decision.recommendation_status_event FROM PUBLIC, qisha_app;
REVOKE ALL ON FUNCTION decision.record_initial_abstention(),
    decision.guard_abstained_evidence_link(), decision.reference_wording(jsonb) FROM PUBLIC, qisha_app;

CREATE OR REPLACE FUNCTION decision.guard_recommendation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    coverage text;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'draft is immutable' USING ERRCODE = '42501';
    END IF;
    IF NEW.state = 'abstained' THEN
        -- Conflicts with the foreign-key lock used by a superseding M06 event.
        -- The next statement must see a fresh snapshot after waiting for that lock.
        IF current_setting('transaction_isolation') <> 'read committed' THEN
            RAISE EXCEPTION 'Abstention persistence requires read committed isolation'
                USING ERRCODE = '25000';
        END IF;
        PERFORM 1 FROM measure.calculation_run r
        WHERE (r.tenant_id, r.program_id, r.cohort_id, r.id) =
            (NEW.tenant_id, NEW.program_id, NEW.cohort_id, NEW.run_id)
          AND r.input_manifest_sha256 = NEW.evidence->>'manifest_sha256'
        FOR UPDATE;
        IF NOT FOUND OR EXISTS (
            SELECT 1 FROM measure.result_status_event s
            WHERE (s.tenant_id, s.run_id) = (NEW.tenant_id, NEW.run_id)
        ) OR NOT EXISTS (
            SELECT 1 FROM decision.recommendation_rule_version r
            WHERE (r.tenant_id, r.id, r.state) = (NEW.tenant_id, NEW.rule_id, 'approved')
              AND r.version::text = NEW.evidence->>'rule_version'
              AND r.content_sha256 = NEW.evidence->>'rule_content_sha256'
              AND decision.reference_wording(r.content)
        ) OR NEW.draft_sha256 IS DISTINCT FROM encode(sha256(convert_to(
            'abstention:v1:' || NEW.tenant_id::text || ':' || NEW.program_id::text || ':' ||
            NEW.cohort_id::text || ':' || NEW.run_id::text || ':' || NEW.rule_id::text || ':' ||
            (NEW.evidence->>'manifest_sha256') || ':' ||
            (NEW.evidence->>'rule_content_sha256') || ':' || NEW.reason_code, 'UTF8')), 'hex') THEN
            RAISE EXCEPTION 'abstention requires deterministic identity and current, scoped provenance'
                USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM decision.recommendation_rule_version r
        WHERE (r.tenant_id, r.id, r.state) = (NEW.tenant_id, NEW.rule_id, 'approved')
          AND r.version::text = NEW.evidence->>'rule_version'
          AND r.content_sha256 = NEW.evidence->>'rule_content_sha256'
          AND r.content->>'metric' = NEW.evidence->>'metric'
          AND r.content->>'threshold' = NEW.evidence->>'threshold'
          AND r.content->>'template_en' = NEW.evidence->>'template_en'
          AND r.content->>'template_ar' = NEW.evidence->>'template_ar'
          AND r.content->>'output_type' = NEW.evidence->>'output_type'
          AND r.content->>'output_type' = 'training_action'
          AND decision.reference_wording(r.content)
    ) OR NOT EXISTS (
        SELECT 1 FROM measure.calculation_run r
        WHERE (r.tenant_id, r.program_id, r.cohort_id, r.id) =
            (NEW.tenant_id, NEW.program_id, NEW.cohort_id, NEW.run_id)
          AND r.input_manifest_sha256 = NEW.evidence->>'manifest_sha256'
          AND NOT EXISTS (
              SELECT 1 FROM measure.result_status_event s
              WHERE (s.tenant_id, s.run_id) = (r.tenant_id, r.id)
          )
    ) THEN
        RAISE EXCEPTION 'approved rule and current, scoped run provenance are required'
            USING ERRCODE = '23514';
    END IF;
    coverage := NEW.evidence->>'coverage_pct';
    IF coverage ~ '^[0-9]+([.][0-9]+|/[1-9][0-9]*)?$'
        AND split_part(coverage, '/', 1)::numeric >
            100 * coalesce(nullif(split_part(coverage, '/', 2), '')::numeric, 1) THEN
        RAISE EXCEPTION 'evidence coverage is outside its domain' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
RESET ROLE;
