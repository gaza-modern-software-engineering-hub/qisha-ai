-- S2-BL-015 manual triage and sanitized feedback (M07, NLP OFF).
-- Disposable L2 only. Label source is manual by constraint; there is
-- no model/confidence column and no NLP enable flag to flip.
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
CREATE TABLE decision.theme_taxonomy_version (
    tenant_id uuid NOT NULL,
    version_id text NOT NULL,
    approved boolean NOT NULL DEFAULT false,
    PRIMARY KEY (tenant_id, version_id)
);
CREATE TABLE decision.theme_taxonomy_theme (
    tenant_id uuid NOT NULL,
    version_id text NOT NULL,
    theme_code text NOT NULL CHECK (theme_code ~ '^[a-z][a-z0-9_]*$'),
    PRIMARY KEY (tenant_id, version_id, theme_code),
    FOREIGN KEY (tenant_id, version_id)
        REFERENCES decision.theme_taxonomy_version
);
CREATE TABLE decision.feedback_response (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    redacted_text text,
    redaction_status text NOT NULL
        CHECK (redaction_status IN ('redacted', 'pending')),
    response_state text NOT NULL CHECK (response_state IN
        ('responded', 'no_response', 'not_applicable')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    CHECK (response_state <> 'responded'
           OR redaction_status <> 'redacted'
           OR redacted_text IS NOT NULL),
    CHECK (response_state = 'responded' OR redacted_text IS NULL)
);
CREATE TABLE decision.triage_label (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    response_id uuid NOT NULL,
    theme_code text NOT NULL,
    taxonomy_version text NOT NULL,
    label_source text NOT NULL DEFAULT 'manual'
        CHECK (label_source = 'manual'),
    classifier_id uuid NOT NULL,
    labelled_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, response_id)
        REFERENCES decision.feedback_response,
    FOREIGN KEY (tenant_id, taxonomy_version)
        REFERENCES decision.theme_taxonomy_version
);
CREATE TABLE decision.triage_command (
    tenant_id uuid NOT NULL,
    classifier_id uuid NOT NULL,
    idempotency_key text NOT NULL,
    response_id uuid NOT NULL,
    theme_code text NOT NULL,
    taxonomy_version text NOT NULL,
    label_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, classifier_id, idempotency_key),
    FOREIGN KEY (tenant_id, label_id)
        REFERENCES decision.triage_label
);
ALTER TABLE decision.theme_taxonomy_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.theme_taxonomy_version FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.theme_taxonomy_theme ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.theme_taxonomy_theme FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.feedback_response ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.feedback_response FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.triage_label ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.triage_label FORCE ROW LEVEL SECURITY;
ALTER TABLE decision.triage_command ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.triage_command FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.theme_taxonomy_version TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.theme_taxonomy_theme TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.feedback_response TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.triage_label TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY tenant ON decision.triage_command TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE FUNCTION decision.validate_triage_label() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM decision.theme_taxonomy_version v
                   WHERE v.tenant_id = NEW.tenant_id
                     AND v.version_id = NEW.taxonomy_version
                     AND v.approved) THEN
        RAISE EXCEPTION 'taxonomy_not_approved';
    END IF;
    IF NEW.theme_code NOT IN ('unclear', 'no_applicable_theme')
       AND NOT EXISTS (SELECT 1 FROM decision.theme_taxonomy_theme th
                       WHERE th.tenant_id = NEW.tenant_id
                         AND th.version_id = NEW.taxonomy_version
                         AND th.theme_code = NEW.theme_code) THEN
        RAISE EXCEPTION 'theme_not_in_taxonomy';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM decision.feedback_response r
                   WHERE r.tenant_id = NEW.tenant_id
                     AND r.id = NEW.response_id
                     AND r.redaction_status = 'redacted'
                     AND r.response_state = 'responded') THEN
        RAISE EXCEPTION 'response_not_triagable';
    END IF;
    UPDATE decision.feedback_response
       SET version = version + 1
     WHERE tenant_id = NEW.tenant_id AND id = NEW.response_id;
    RETURN NEW;
END $$;
CREATE TRIGGER triage_label_validate
    BEFORE INSERT ON decision.triage_label
    FOR EACH ROW EXECUTE FUNCTION decision.validate_triage_label();
CREATE FUNCTION decision.validate_triage_command() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM decision.triage_label l
                   WHERE l.tenant_id = NEW.tenant_id
                     AND l.id = NEW.label_id
                     AND l.response_id = NEW.response_id
                     AND l.theme_code = NEW.theme_code
                     AND l.taxonomy_version = NEW.taxonomy_version
                     AND l.classifier_id = NEW.classifier_id) THEN
        RAISE EXCEPTION 'command_label_mismatch';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER triage_command_validate
    BEFORE INSERT ON decision.triage_command
    FOR EACH ROW EXECUTE FUNCTION decision.validate_triage_command();
CREATE POLICY owner_read ON decision.theme_taxonomy_version
    TO qisha_f05_03_owner USING (true);
CREATE POLICY owner_read ON decision.theme_taxonomy_theme
    TO qisha_f05_03_owner USING (true);
CREATE POLICY owner_rw ON decision.feedback_response
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE POLICY owner_read ON decision.triage_label
    TO qisha_f05_03_owner USING (true);
GRANT USAGE ON SCHEMA decision TO qisha_app;
GRANT SELECT ON decision.theme_taxonomy_version,
    decision.theme_taxonomy_theme, decision.feedback_response,
    decision.triage_label, decision.triage_command TO qisha_app;
-- Append-only labels: INSERT only, never UPDATE/DELETE for the app.
GRANT INSERT ON decision.triage_label, decision.triage_command
    TO qisha_app;
-- P10: the M12 success event lives in the same transaction as the
-- label and idempotency command; any failure rolls back all three.
CREATE TABLE decision.triage_audit_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    action text NOT NULL CHECK (action IN
        ('triage.labelled', 'nlp.activation_refused',
         'feedback.text_viewed')),
    actor_id uuid NOT NULL,
    response_id uuid,
    label_id uuid,
    outcome text NOT NULL CHECK (outcome IN ('succeeded', 'denied')),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, label_id)
        REFERENCES decision.triage_label,
    CHECK (action <> 'triage.labelled' OR outcome <> 'succeeded'
           OR (label_id IS NOT NULL AND response_id IS NOT NULL))
);
ALTER TABLE decision.triage_audit_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.triage_audit_event FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.triage_audit_event TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_read ON decision.triage_audit_event
    TO qisha_f05_03_owner USING (true);
GRANT INSERT ON decision.triage_audit_event TO qisha_app;
