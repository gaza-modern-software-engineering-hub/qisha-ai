-- S3-BL-018/019 internal assessment and survey (disposable only).
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
CREATE SCHEMA IF NOT EXISTS assess AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE assess.assessment_session (
    tenant_id text NOT NULL,
    session_id text NOT NULL CHECK (session_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND session_id !~ '^[0-9a-fA-F]{64}$'),
    cohort_id text NOT NULL CHECK (cohort_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    instrument_version text NOT NULL CHECK (instrument_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    occurrence_id text NOT NULL CHECK (occurrence_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    purpose_notice_version text NOT NULL CHECK (purpose_notice_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    state text NOT NULL CHECK (state IN ('open','locked')),
    version integer NOT NULL CHECK (version >= 1),
    window_start timestamptz NOT NULL,
    window_end timestamptz NOT NULL CHECK (window_end > window_start),
    PRIMARY KEY (tenant_id, session_id)
);
CREATE TABLE assess.attempt (
    tenant_id text NOT NULL,
    attempt_id text NOT NULL CHECK (attempt_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    session_id text NOT NULL,
    trainee_id text NOT NULL CHECK (trainee_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    attempt_seq integer NOT NULL CHECK (attempt_seq BETWEEN 1 AND 10),
    state text NOT NULL CHECK (state IN ('started','submitted')),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    FOREIGN KEY (tenant_id, session_id)
        REFERENCES assess.assessment_session (tenant_id, session_id),
    UNIQUE (tenant_id, session_id, trainee_id, attempt_seq),
    PRIMARY KEY (tenant_id, attempt_id)
);
CREATE TABLE assess.assessor_score (
    tenant_id text NOT NULL,
    assessor_id text NOT NULL CHECK (assessor_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    membership_id text NOT NULL CHECK (membership_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    indicator text NOT NULL CHECK (indicator ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    instrument_version text NOT NULL CHECK (instrument_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    occurrence_id text NOT NULL CHECK (occurrence_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    rubric_version text NOT NULL CHECK (rubric_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    cohort_id text NOT NULL CHECK (cohort_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    score numeric NOT NULL,
    PRIMARY KEY (tenant_id, assessor_id, membership_id, indicator,
                 instrument_version, occurrence_id)
);
CREATE TABLE assess.survey (
    tenant_id text NOT NULL,
    survey_id text NOT NULL CHECK (survey_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    cohort_id text NOT NULL CHECK (cohort_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    instrument_version text NOT NULL CHECK (instrument_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    purpose_notice_version text NOT NULL CHECK (purpose_notice_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    state text NOT NULL CHECK (state IN ('open','closed')),
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    closes_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, survey_id)
);
CREATE FUNCTION assess.answers_closed(value jsonb) RETURNS boolean
LANGUAGE sql IMMUTABLE AS $$
    SELECT jsonb_typeof(value) = 'object' AND value <> '{}'::jsonb
       AND NOT EXISTS (SELECT 1 FROM jsonb_each(value) AS kv
           WHERE jsonb_typeof(kv.value) <> 'string'
              OR kv.value #>> '{}' !~
                 '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$')
$$;
CREATE TABLE assess.survey_response (
    tenant_id text NOT NULL,
    response_id text NOT NULL CHECK (response_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    survey_id text NOT NULL,
    trainee_id text NOT NULL CHECK (trainee_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    answers jsonb NOT NULL CHECK (assess.answers_closed(answers)),
    FOREIGN KEY (tenant_id, survey_id)
        REFERENCES assess.survey (tenant_id, survey_id),
    UNIQUE (tenant_id, survey_id, trainee_id),
    PRIMARY KEY (tenant_id, response_id)
);
CREATE TABLE assess.purpose_notice (
    tenant_id text NOT NULL,
    notice_version text NOT NULL CHECK (notice_version ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    channel text NOT NULL CHECK (channel IN ('internal_assessment','survey')),
    approved boolean NOT NULL CHECK (approved = true),
    PRIMARY KEY (tenant_id, notice_version, channel)
);
ALTER TABLE assess.purpose_notice ENABLE ROW LEVEL SECURITY;
ALTER TABLE assess.purpose_notice FORCE ROW LEVEL SECURITY;
CREATE POLICY notice_tenant ON assess.purpose_notice
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
GRANT SELECT ON assess.purpose_notice TO qisha_app;
ALTER TABLE assess.assessment_session ENABLE ROW LEVEL SECURITY;
ALTER TABLE assess.assessment_session FORCE ROW LEVEL SECURITY;
ALTER TABLE assess.attempt ENABLE ROW LEVEL SECURITY;
ALTER TABLE assess.attempt FORCE ROW LEVEL SECURITY;
ALTER TABLE assess.assessor_score ENABLE ROW LEVEL SECURITY;
ALTER TABLE assess.assessor_score FORCE ROW LEVEL SECURITY;
ALTER TABLE assess.survey ENABLE ROW LEVEL SECURITY;
ALTER TABLE assess.survey FORCE ROW LEVEL SECURITY;
ALTER TABLE assess.survey_response ENABLE ROW LEVEL SECURITY;
ALTER TABLE assess.survey_response FORCE ROW LEVEL SECURITY;
CREATE POLICY session_tenant ON assess.assessment_session
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY attempt_tenant ON assess.attempt
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY score_tenant ON assess.assessor_score
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY survey_tenant ON assess.survey
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY response_tenant ON assess.survey_response
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
GRANT USAGE ON SCHEMA assess TO qisha_app;
GRANT SELECT ON assess.assessment_session TO qisha_app;
GRANT SELECT ON assess.attempt TO qisha_app;
GRANT SELECT ON assess.assessor_score TO qisha_app;
GRANT SELECT ON assess.survey TO qisha_app;
GRANT SELECT ON assess.survey_response TO qisha_app;
