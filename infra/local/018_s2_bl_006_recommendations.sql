-- S2-BL-006 private recommendation storage for the disposable L2 profile.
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
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    rule_code text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    content jsonb NOT NULL,
    state text NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'approved')),
    drafter_id uuid NOT NULL,
    approver_id uuid,
    content_sha256 text CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, rule_code, version),
    CHECK ((state = 'draft' AND approver_id IS NULL AND content_sha256 IS NULL)
        OR (state = 'approved' AND approver_id IS NOT NULL
            AND approver_id <> drafter_id AND content_sha256 IS NOT NULL)),
    CHECK ((jsonb_typeof(content) = 'object'
        AND (content - ARRAY['rule_code', 'metric', 'operator', 'threshold',
             'coverage_threshold', 'output_type', 'template_en', 'template_ar',
             'exceptions', 'required_evidence']) = '{}'::jsonb
        AND jsonb_typeof(content->'rule_code') = 'string'
        AND content->>'rule_code' = rule_code
        AND jsonb_typeof(content->'metric') = 'string'
        AND content->>'metric' IN ('improvement_pp', 'improvement_raw',
             'pair_coverage_pct', 'evidence_coverage_pct', 'attainment_pct', 'mean_gap_pp')
        AND jsonb_typeof(content->'operator') = 'string'
        AND content->>'operator' IN ('lt', 'lte', 'gt', 'gte')
        AND jsonb_typeof(content->'output_type') = 'string'
        AND content->>'output_type' IN ('training_action', 'evidence_request', 'abstain')
        AND jsonb_typeof(content->'threshold') = 'string'
        AND length(btrim(content->>'threshold')) > 0
        AND jsonb_typeof(content->'coverage_threshold') = 'string'
        AND length(btrim(content->>'coverage_threshold')) > 0
        AND jsonb_typeof(content->'template_en') = 'string'
        AND length(btrim(content->>'template_en')) > 0
        AND jsonb_typeof(content->'template_ar') = 'string'
        AND length(btrim(content->>'template_ar')) > 0
        AND jsonb_typeof(content->'exceptions') = 'array'
        AND jsonb_typeof(content->'required_evidence') = 'array'
        AND content->'required_evidence' <> '[]'::jsonb
        AND NOT jsonb_path_exists(content, '$.exceptions[*] ? (@.type() != "string")')
        AND NOT jsonb_path_exists(content, '$.required_evidence[*] ? (@.type() != "string")')
        AND lower(concat(content->>'template_en', ' ', content->>'template_ar')) !~
            '(caus|because|certif|qualif|predict|guarantee|will improve|will achieve|female|male|gender|age group|nationality|blame|punish|sanction|discriminat|penaliz|بسبب|يسبب|يتنبأ|سيتحسن|مؤهل|معتمد|إناث|ذكور|جنس|يلام|عقوبة|يعاقب)') IS TRUE)
);

CREATE FUNCTION decision.rule_content_digest(rule_content jsonb, rule_version integer)
RETURNS text LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
    SELECT encode(sha256(convert_to(
        '{"content":{' || string_agg(to_jsonb(field)::text || ':' ||
            CASE jsonb_typeof(value)
                WHEN 'array' THEN '[' || coalesce((
                    SELECT string_agg(item::text, ',' ORDER BY position)
                    FROM jsonb_array_elements(value) WITH ORDINALITY AS items(item, position)
                ), '') || ']'
                ELSE value::text
            END, ',' ORDER BY field COLLATE "C") ||
        '},"version":' || rule_version::text || '}', 'UTF8')), 'hex')
    FROM jsonb_each(rule_content) AS fields(field, value)
$$;

ALTER TABLE decision.recommendation_rule_version ADD CONSTRAINT recommendation_rule_digest
    CHECK (state <> 'approved' OR
           (content_sha256 = decision.rule_content_digest(content, version)) IS TRUE);

CREATE FUNCTION decision.guard_recommendation_rule() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP <> 'INSERT' AND OLD.state = 'approved' THEN
        RAISE EXCEPTION 'approved rule version is immutable' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' AND NEW.state <> 'draft' THEN
        RAISE EXCEPTION 'rules start as draft' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.tenant_id, NEW.id, NEW.rule_code, NEW.version, NEW.drafter_id)
        IS DISTINCT FROM (OLD.tenant_id, OLD.id, OLD.rule_code, OLD.version, OLD.drafter_id) THEN
        RAISE EXCEPTION 'rule identity and drafter are immutable' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER recommendation_rule_guard
    BEFORE INSERT OR UPDATE OR DELETE ON decision.recommendation_rule_version
    FOR EACH ROW EXECUTE FUNCTION decision.guard_recommendation_rule();

CREATE TABLE decision.recommendation (
    tenant_id uuid NOT NULL,
    id text NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    rule_id uuid NOT NULL,
    run_id uuid NOT NULL,
    draft_sha256 text NOT NULL CHECK (draft_sha256 ~ '^[a-f0-9]{64}$'),
    evidence jsonb NOT NULL,
    state text NOT NULL DEFAULT 'draft' CHECK (state IN
        ('draft', 'pending_review', 'abstained', 'evidence_request')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, draft_sha256),
    FOREIGN KEY (tenant_id, program_id, cohort_id) REFERENCES core.cohort(tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, rule_id) REFERENCES decision.recommendation_rule_version,
    FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run,
    CHECK (id = left(draft_sha256, 32)),
    CHECK ((jsonb_typeof(evidence) = 'object'
        AND (evidence - ARRAY['run_id', 'manifest_sha256', 'rule_version_id', 'rule_version',
             'rule_content_sha256', 'metric', 'observed', 'threshold', 'coverage_pct',
             'denominator', 'instrument_version', 'period', 'limitations', 'claim_type',
             'template_en', 'template_ar', 'output_type']) = '{}'::jsonb
        AND jsonb_typeof(evidence->'metric') = 'string'
        AND jsonb_typeof(evidence->'observed') = 'string'
        AND evidence->>'observed' ~ '^-?[0-9]+([.][0-9]+|/[1-9][0-9]*)?$'
        AND jsonb_typeof(evidence->'denominator') = 'number'
        AND evidence->>'denominator' ~ '^[1-9][0-9]*$'
        AND jsonb_typeof(evidence->'coverage_pct') IN ('string', 'number')
        AND evidence->>'coverage_pct' ~ '^[0-9]+([.][0-9]+|/[1-9][0-9]*)?$'
        AND jsonb_typeof(evidence->'instrument_version') = 'string'
        AND length(btrim(evidence->>'instrument_version')) > 0
        AND jsonb_typeof(evidence->'rule_version_id') = 'string'
        AND evidence->>'rule_version_id' IN (rule_id::text, replace(rule_id::text, '-', ''))
        AND jsonb_typeof(evidence->'rule_version') = 'number'
        AND jsonb_typeof(evidence->'rule_content_sha256') = 'string'
        AND jsonb_typeof(evidence->'period') = 'string'
        AND length(btrim(evidence->>'period')) > 0
        AND jsonb_typeof(evidence->'limitations') = 'string'
        AND length(btrim(evidence->>'limitations')) > 0
        AND evidence->>'claim_type' = 'descriptive'
        AND evidence->>'run_id' = run_id::text
        AND jsonb_typeof(evidence->'manifest_sha256') = 'string') IS TRUE)
);

CREATE FUNCTION decision.guard_recommendation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    coverage text;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'draft is immutable' USING ERRCODE = '42501';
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

CREATE TRIGGER recommendation_guard
    BEFORE INSERT OR UPDATE OR DELETE ON decision.recommendation
    FOR EACH ROW EXECUTE FUNCTION decision.guard_recommendation();

CREATE TABLE decision.recommendation_evidence (
    tenant_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    draft_version bigint NOT NULL CHECK (draft_version > 0),
    actor_id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('theme_aggregate', 'no_feedback_evidence')),
    taxonomy_version text,
    theme_codes text[],
    history_sha256 text CHECK (history_sha256 ~ '^[a-f0-9]{64}$'),
    release_ref text,
    projection_sha256 text CHECK (projection_sha256 ~ '^[a-f0-9]{64}$'),
    PRIMARY KEY (tenant_id, recommendation_id),
    UNIQUE (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id) REFERENCES decision.recommendation,
    FOREIGN KEY (tenant_id, taxonomy_version) REFERENCES decision.theme_taxonomy_version,
    CHECK ((kind = 'theme_aggregate' AND taxonomy_version IS NOT NULL AND theme_codes IS NOT NULL
            AND cardinality(theme_codes) BETWEEN 1 AND 32 AND array_position(theme_codes, NULL) IS NULL
            AND release_ref IS NOT NULL AND length(release_ref) BETWEEN 1 AND 255
            AND projection_sha256 IS NOT NULL AND history_sha256 IS NOT NULL)
        OR (kind = 'no_feedback_evidence' AND taxonomy_version IS NULL AND theme_codes IS NULL
            AND release_ref IS NULL AND projection_sha256 IS NULL AND history_sha256 IS NULL))
);

CREATE TABLE decision.recommendation_command (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    actor_id uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('draft_rule', 'generate', 'link_feedback')),
    idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 255),
    request jsonb NOT NULL CHECK (jsonb_typeof(request) = 'object'),
    response jsonb NOT NULL CHECK (jsonb_typeof(response) = 'object'),
    PRIMARY KEY (tenant_id, actor_id, operation, idempotency_key)
);

CREATE FUNCTION decision.reject_recommendation_history_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'recommendation evidence and receipts are append-only'
        USING ERRCODE = '42501';
END $$;

CREATE TRIGGER recommendation_evidence_immutable
    BEFORE UPDATE OR DELETE ON decision.recommendation_evidence
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();
CREATE TRIGGER recommendation_command_immutable
    BEFORE UPDATE OR DELETE ON decision.recommendation_command
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();
-- Bindings must obtain canonical command authority and append to audit.audit_event
-- in the mutation transaction before any application entry point can be granted.
DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'decision.recommendation_rule_version'::regclass, 'decision.recommendation'::regclass,
        'decision.recommendation_evidence'::regclass, 'decision.recommendation_command'::regclass
    ] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())',
            relation);
    END LOOP;
END $$;

REVOKE ALL ON FUNCTION decision.rule_content_digest(jsonb, integer),
    decision.guard_recommendation_rule(), decision.guard_recommendation(),
    decision.reject_recommendation_history_change() FROM PUBLIC;
RESET ROLE;
