-- S2-BL-013 competency decisions (disposable only).
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
CREATE SCHEMA IF NOT EXISTS passport AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE passport.competency_decision (
    tenant_id text NOT NULL,
    decision_id text NOT NULL CHECK (decision_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    program_id text NOT NULL CHECK (program_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND program_id !~ '^[0-9a-fA-F]{64}$'),
    trainee_in_program_id text NOT NULL,
    rubric_version_id text NOT NULL,
    skill_code text NOT NULL,
    skill_version text NOT NULL,
    reason_ref text NOT NULL CHECK (reason_ref ~ '^[0-9a-f]{24}$'),
    state text NOT NULL CHECK (state IN ('reviewed_met','reviewed_not_met')),
    reviewer_id text NOT NULL,
    assessor_ids text[] NOT NULL CHECK (cardinality(assessor_ids) >= 1),
    cohort_trainer_id text NOT NULL,
    agreement_plan_ref text NOT NULL CHECK (agreement_plan_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND agreement_plan_ref !~ '^[0-9a-fA-F]{64}$'),
    instrument_type text NOT NULL CHECK (instrument_type = 'observed_performance'),
    UNIQUE (tenant_id, program_id, trainee_in_program_id, skill_code, skill_version),
    
    PRIMARY KEY (tenant_id, decision_id)
);
ALTER TABLE passport.competency_decision ENABLE ROW LEVEL SECURITY;
ALTER TABLE passport.competency_decision FORCE ROW LEVEL SECURITY;
CREATE POLICY competency_tenant ON passport.competency_decision
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY competency_owner ON passport.competency_decision
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT USAGE ON SCHEMA passport TO qisha_app;
GRANT SELECT ON passport.competency_decision TO qisha_app;
CREATE FUNCTION passport.canon_identity(v text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN btrim(v) ~* '^(urn:uuid:)?\{?[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}\}?$'
        THEN regexp_replace(lower(btrim(v)), '^(urn:uuid:)|[{}-]', '', 'g')
        ELSE btrim(v) END
$$;
CREATE FUNCTION passport.competency_separation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF passport.canon_identity(NEW.reviewer_id)
       = passport.canon_identity(NEW.cohort_trainer_id) THEN
        RAISE EXCEPTION 'reviewer is trainer';
    END IF;
    IF NEW.trainee_in_program_id ~ '^[0-9a-fA-F]{64}$'
       OR NEW.rubric_version_id ~ '^[0-9a-fA-F]{64}$'
       OR NEW.skill_code ~ '^[0-9a-fA-F]{64}$'
       OR NEW.skill_version ~ '^[0-9a-fA-F]{64}$'
       OR NEW.decision_id ~ '^[0-9a-fA-F]{64}$'
       OR EXISTS (SELECT 1 FROM unnest(NEW.assessor_ids) a WHERE a ~ '^[0-9a-fA-F]{64}$') THEN
        RAISE EXCEPTION 'sha-shaped ref';
    END IF;
    IF NEW.trainee_in_program_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
       OR NEW.rubric_version_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
       OR NEW.skill_code !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
       OR NEW.skill_version !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
       OR NEW.reviewer_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
       OR NEW.cohort_trainer_id !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
       OR NEW.reviewer_id ~ '^[0-9a-fA-F]{64}$'
       OR NEW.cohort_trainer_id ~ '^[0-9a-fA-F]{64}$'
       OR EXISTS (SELECT 1 FROM unnest(NEW.assessor_ids) a
                  WHERE a <> btrim(a) OR a = ''
                     OR a !~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
       OR (SELECT count(*) FROM unnest(NEW.assessor_ids))
          <> (SELECT count(DISTINCT passport.canon_identity(a))
              FROM unnest(NEW.assessor_ids) a) THEN
        RAISE EXCEPTION 'invalid competency shape';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(NEW.assessor_ids) a
               WHERE passport.canon_identity(a) = passport.canon_identity(NEW.reviewer_id)) THEN
        RAISE EXCEPTION 'reviewer is assessor';
    END IF;
    RETURN NEW;
END
$$;
CREATE TRIGGER competency_separation_guard
    BEFORE INSERT OR UPDATE ON passport.competency_decision
    FOR EACH ROW EXECUTE FUNCTION passport.competency_separation();
RESET ROLE;
