-- S2-BL-012 derived Passport dimensions. Disposable only.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
CREATE SCHEMA IF NOT EXISTS passport AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE passport.dimension_record (
    tenant_id uuid NOT NULL,
    program_id text NOT NULL
        CHECK (program_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    trainee_in_program_id text NOT NULL
        CHECK (trainee_in_program_id
            ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    skill_code text NOT NULL CHECK (skill_code ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    skill_version text NOT NULL CHECK (skill_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    dimension text NOT NULL CHECK (dimension IN (
        'attendance','completion','learning_improvement',
        'threshold_attainment','evidence_sufficiency',
        'reviewed_practical_competency',
        'institutional_certification')),
    state text NOT NULL,
    source_ref text CHECK (source_ref IS NULL OR (source_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND source_ref !~ '^[0-9a-fA-F]{64}$')),
    value text CHECK (value IS NULL OR value ~ '^-?[0-9]+(/[1-9][0-9]*)?$'),
    unit text CHECK (unit IS NULL OR unit IN ('pp','raw')),
    reason text CHECK (reason IS NULL OR reason
        ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    instrument_type text CHECK (instrument_type IS NULL
        OR instrument_type IN (
            'knowledge','observed_performance','self_report')),
    instrument_version text CHECK (instrument_version IS NULL
        OR instrument_version
            ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    needs_re_review boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, program_id, trainee_in_program_id,
                 skill_code, skill_version, dimension),
    CHECK (dimension NOT IN ('attendance','completion')
           OR state = 'unassessed'),
    CHECK (dimension <> 'institutional_certification'
           OR state = 'external_not_recorded'),
    CHECK (dimension <> 'learning_improvement'
           OR state IN ('available','unavailable')),
    CHECK (dimension <> 'threshold_attainment'
           OR state IN ('attained','not_attained','unavailable')),
    CHECK (dimension <> 'evidence_sufficiency'
           OR state IN ('sufficient','partial','self_reported',
                        'insufficient','unassessed')),
    CHECK (dimension <> 'reviewed_practical_competency'
           OR state IN ('reviewed_met','reviewed_not_met',
                        'pending_review','unassessed')),
    CHECK (state NOT IN ('reviewed_met','reviewed_not_met')
           OR source_ref IS NOT NULL),
    CHECK (dimension = 'learning_improvement' OR value IS NULL),
    CHECK (state <> 'unavailable' OR value IS NULL),
    CHECK (dimension <> 'learning_improvement'
           OR state <> 'available'
           OR (value IS NOT NULL AND unit IS NOT NULL)),
    CHECK (dimension = 'learning_improvement' OR unit IS NULL),
    CHECK (dimension = 'evidence_sufficiency'
           OR (instrument_type IS NULL
               AND instrument_version IS NULL)),
    CHECK (state <> 'sufficient'
           OR (instrument_type IS NOT NULL
               AND instrument_type IN (
                    'knowledge','observed_performance'))),
    CHECK (dimension NOT IN (
                'attendance','completion',
                'institutional_certification')
           OR (unit IS NULL AND instrument_type IS NULL
               AND source_ref IS NULL AND value IS NULL
               AND needs_re_review = false)),
    CHECK (dimension NOT IN ('attendance','completion')
           OR reason IS NULL OR reason = 'no_approved_source'),
    CHECK (dimension <> 'institutional_certification'
           OR reason IS NULL),
    CHECK (state <> 'unavailable' OR unit IS NULL),
    CHECK (dimension <> 'learning_improvement'
           OR state <> 'unavailable' OR reason IS NOT NULL),
    CHECK (unit <> 'pp' OR value IS NULL OR (
        CASE WHEN position('/' in value) > 0
             THEN split_part(value,'/',1)::numeric
                  / split_part(value,'/',2)::numeric
             ELSE value::numeric END BETWEEN -100 AND 100)),
    CHECK (dimension <> 'evidence_sufficiency'
           OR (reason IS NULL AND needs_re_review = false)),
    CHECK (state <> 'self_reported'
           OR instrument_type IS NULL
           OR instrument_type = 'self_report'),
    CHECK (program_id !~ '^[0-9a-fA-F]{64}$'
           AND trainee_in_program_id !~ '^[0-9a-fA-F]{64}$'
           AND skill_code !~ '^[0-9a-fA-F]{64}$'
           AND skill_version !~ '^[0-9a-fA-F]{64}$'
           AND (reason IS NULL
                OR reason !~ '^[0-9a-fA-F]{64}$')
           AND (instrument_version IS NULL
                OR instrument_version !~ '^[0-9a-fA-F]{64}$'))
);
CREATE VIEW passport.passport_dimension_v
    WITH (security_invoker = true) AS
    SELECT tenant_id, program_id, trainee_in_program_id, skill_code,
           skill_version, dimension, state, source_ref, value, unit,
           reason, instrument_type, instrument_version, needs_re_review
    FROM passport.dimension_record;
ALTER TABLE passport.dimension_record ENABLE ROW LEVEL SECURITY;
ALTER TABLE passport.dimension_record FORCE ROW LEVEL SECURITY;
CREATE POLICY passport_tenant ON passport.dimension_record
    TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY passport_owner ON passport.dimension_record
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT USAGE ON SCHEMA passport TO qisha_app;
GRANT SELECT ON passport.dimension_record TO qisha_app;
GRANT SELECT ON passport.passport_dimension_v TO qisha_app;
RESET ROLE;
