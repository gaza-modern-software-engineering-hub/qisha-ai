-- S2-BL-014 correction appeals (disposable only).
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
CREATE OR REPLACE FUNCTION passport.canon_identity(v text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN regexp_replace(lower(btrim(v)),
               '^(urn:uuid:)|[{}-]', '', 'g') ~ '^[0-9a-f]{32}$'
        THEN regexp_replace(lower(btrim(v)),
               '^(urn:uuid:)|[{}-]', '', 'g')
        ELSE btrim(v) END
$$;
CREATE TABLE passport.correction_appeal (
    tenant_id text NOT NULL,
    appeal_id text NOT NULL CHECK (appeal_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    program_id text NOT NULL CHECK (program_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND program_id !~ '^[0-9a-fA-F]{64}$'),
    trainee_in_program_id text NOT NULL CHECK (trainee_in_program_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND trainee_in_program_id !~ '^[0-9a-fA-F]{64}$'),
    evidence_item_ref text NOT NULL CHECK (evidence_item_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND evidence_item_ref !~ '^[0-9a-fA-F]{64}$'),
    state text NOT NULL CHECK (state IN ('submitted','escalated','accepted','rejected')),
    version integer NOT NULL CHECK (version >= 1),
    requester_id text NOT NULL,
    handler_id text,
    original_decision_maker_id text NOT NULL,
    assessor_id text NOT NULL,
    reason_code text NOT NULL CHECK (reason_code ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    competency_impact boolean NOT NULL,
    decision_reason_ref text,
    assigned_to text CHECK (assigned_to IS NULL OR assigned_to ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    handler_role text CHECK (handler_role IS NULL OR handler_role IN ('MEOfficer','ExpertApprover')),
    decision_reason text CHECK (decision_reason IS NULL OR length(decision_reason) <= 500),
    note text CHECK (note IS NULL OR length(note) <= 500),
    history jsonb CHECK (history IS NULL OR history::text ~ '^\[(\{"state": "(submitted|escalated|accepted|rejected)", "handler_role": (null|"(MEOfficer|ExpertApprover)")\}(, \{"state": "(submitted|escalated|accepted|rejected)", "handler_role": (null|"(MEOfficer|ExpertApprover)")\})*)?\]$'),
    escalation_reason text CHECK (escalation_reason IS NULL OR length(escalation_reason) <= 500),
    decision_reason_code text CHECK (decision_reason_code IS NULL OR decision_reason_code = 'decision_recorded'),
    PRIMARY KEY (tenant_id, appeal_id),
    CHECK (requester_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND requester_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (handler_id IS NULL OR (handler_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'
        AND passport.canon_identity(handler_id) <> passport.canon_identity(requester_id)
        AND (original_decision_maker_id IS NULL
             OR passport.canon_identity(handler_id) <> passport.canon_identity(original_decision_maker_id))
        AND (assessor_id IS NULL
             OR passport.canon_identity(handler_id) <> passport.canon_identity(assessor_id)))),
    CHECK (original_decision_maker_id IS NULL OR original_decision_maker_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    CHECK (assessor_id IS NULL OR assessor_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    CHECK (state = 'submitted' OR handler_id IS NOT NULL),
    CHECK (state <> 'submitted' OR version = 1),
    CHECK (state = 'submitted' OR version >= 2),
    CHECK (reason_code IS NULL OR reason_code ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    CHECK (decision_reason_ref IS NULL OR decision_reason_ref ~ '^[0-9a-f]{24}$'),
    CHECK (handler_id IS NULL OR handler_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (original_decision_maker_id IS NULL OR original_decision_maker_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (assessor_id IS NULL OR assessor_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (state <> 'submitted' OR (handler_id IS NULL AND handler_role IS NULL AND decision_reason IS NULL AND decision_reason_ref IS NULL)),
    CHECK (state NOT IN ('accepted','rejected') OR (handler_role IS NOT NULL AND decision_reason_ref IS NOT NULL)),
    CHECK (NOT competency_impact OR state NOT IN ('accepted','rejected') OR handler_role = 'ExpertApprover'),
    CHECK (version <= 3),
    CHECK (state <> 'escalated' OR (handler_role = 'MEOfficer' AND version = 2 AND decision_reason IS NULL AND decision_reason_ref IS NULL)),
    CHECK (state NOT IN ('accepted','rejected') OR decision_reason IS NOT NULL),
    CHECK (version < 3 AND state <> 'escalated' OR escalation_reason IS NOT NULL),
    CHECK (state <> 'submitted' OR escalation_reason IS NULL),
    CHECK (reason_code !~ '^[0-9a-fA-F]{64}$' AND appeal_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (assigned_to IS NULL OR assigned_to !~ '^[0-9a-fA-F]{64}$'),
    CHECK (state NOT IN ('accepted','rejected') OR version <> 2
        OR handler_role = CASE WHEN competency_impact
             THEN 'ExpertApprover' ELSE 'MEOfficer' END),
    CHECK (state NOT IN ('accepted','rejected') OR version <> 3
        OR handler_role = 'ExpertApprover')
);
ALTER TABLE passport.correction_appeal ENABLE ROW LEVEL SECURITY;
ALTER TABLE passport.correction_appeal FORCE ROW LEVEL SECURITY;
CREATE POLICY appeal_tenant ON passport.correction_appeal
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY appeal_owner ON passport.correction_appeal
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT USAGE ON SCHEMA passport TO qisha_app;
GRANT SELECT ON passport.correction_appeal TO qisha_app;
CREATE TABLE passport.correction (
    tenant_id text NOT NULL,
    correction_id text NOT NULL CHECK (correction_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    program_id text NOT NULL,
    record_ref text NOT NULL,
    field text NOT NULL CHECK (field ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND field !~ '^[0-9a-fA-F]{64}$'),
    state text NOT NULL CHECK (state IN ('submitted','approved','rejected')),
    version integer NOT NULL CHECK (version >= 1),
    requester_id text NOT NULL,
    performer_id text NOT NULL,
    approver_id text,
    competency_impact boolean NOT NULL,
    original_preserved boolean NOT NULL DEFAULT true,
    new_value jsonb,
    decision_reason_ref text,
    decision_reason text CHECK (decision_reason IS NULL OR length(decision_reason) <= 500),
    request_reason text CHECK (request_reason IS NULL OR length(request_reason) <= 500),
    approver_role text CHECK (approver_role IS NULL OR approver_role IN ('MEOfficer','ExpertApprover')),
    PRIMARY KEY (tenant_id, correction_id),
    CHECK (program_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND program_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (record_ref ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND record_ref !~ '^[0-9a-fA-F]{64}$'),
    CHECK (field ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    CHECK (requester_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$' AND requester_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (performer_id IS NULL OR performer_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    CHECK (approver_id IS NULL OR approver_id ~ '^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$'),
    CHECK (approver_id IS NULL OR (passport.canon_identity(approver_id) <> passport.canon_identity(requester_id)
        AND (performer_id IS NULL OR passport.canon_identity(approver_id) <> passport.canon_identity(performer_id)))),
    CHECK (state = 'submitted' OR approver_id IS NOT NULL),
    CHECK (state = 'submitted' OR version >= 2),
    CHECK (original_preserved),
    CHECK (performer_id IS NULL OR performer_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (approver_id IS NULL OR approver_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (state <> 'submitted' OR (approver_id IS NULL AND approver_role IS NULL AND decision_reason IS NULL AND decision_reason_ref IS NULL AND version = 1)),
    CHECK (NOT competency_impact OR state <> 'approved' OR approver_role = 'ExpertApprover'),
    CHECK (version <= 2),
    CHECK (decision_reason_ref IS NULL OR decision_reason_ref ~ '^[0-9a-f]{24}$'),
    CHECK (state = 'submitted' OR (approver_role IS NOT NULL AND decision_reason_ref IS NOT NULL)),
    CHECK (state <> 'rejected' OR approver_role = 'MEOfficer'),
    CHECK (state = 'submitted' OR decision_reason IS NOT NULL),
    CHECK (correction_id !~ '^[0-9a-fA-F]{64}$'),
    CHECK (state <> 'approved' OR competency_impact OR approver_role = 'MEOfficer'),
    CHECK (new_value IS NOT NULL AND jsonb_typeof(new_value) IN ('number','string','boolean') AND length(new_value::text) <= 502)
);
ALTER TABLE passport.correction ENABLE ROW LEVEL SECURITY;
ALTER TABLE passport.correction FORCE ROW LEVEL SECURITY;
CREATE POLICY correction_tenant ON passport.correction
    TO qisha_app USING (tenant_id = app.current_tenant()::text)
    WITH CHECK (tenant_id = app.current_tenant()::text);
CREATE POLICY correction_owner ON passport.correction
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT SELECT ON passport.correction TO qisha_app;
CREATE UNIQUE INDEX correction_appeal_one_open
    ON passport.correction_appeal (tenant_id, evidence_item_ref, trainee_in_program_id)
    WHERE state IN ('submitted','escalated');
CREATE UNIQUE INDEX correction_one_submitted
    ON passport.correction (tenant_id, record_ref, field)
    WHERE state = 'submitted';
RESET ROLE;
