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
    label_kind text NOT NULL CHECK (label_kind IN ('theme', 'unclear', 'no_applicable_theme')),
    theme_code text,
    CHECK ((label_kind = 'theme') = (theme_code IS NOT NULL)),
    taxonomy_version text NOT NULL,
    response_version bigint NOT NULL CHECK (response_version > 1),
    label_source text NOT NULL DEFAULT 'manual'
        CHECK (label_source = 'manual'),
    classifier_id uuid NOT NULL,
    labelled_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, response_id, response_version),
    FOREIGN KEY (tenant_id, response_id)
        REFERENCES decision.feedback_response,
    FOREIGN KEY (tenant_id, taxonomy_version)
        REFERENCES decision.theme_taxonomy_version
);
CREATE TABLE decision.triage_command (
    tenant_id uuid NOT NULL,
    classifier_id uuid NOT NULL,
    idempotency_key uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    response_id uuid NOT NULL,
    label_kind text NOT NULL CHECK (label_kind IN ('theme', 'unclear', 'no_applicable_theme')),
    theme_code text,
    CHECK ((label_kind = 'theme') = (theme_code IS NOT NULL)),
    taxonomy_version text NOT NULL,
    expected_version bigint NOT NULL CHECK (expected_version > 0),
    label_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, classifier_id, idempotency_key),
    FOREIGN KEY (tenant_id, label_id)
        REFERENCES decision.triage_label
);

-- Only the non-login, forced-RLS owner may touch these base relations.
DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'decision.theme_taxonomy_version'::regclass, 'decision.theme_taxonomy_theme'::regclass,
        'decision.feedback_response'::regclass, 'decision.triage_label'::regclass,
        'decision.triage_command'::regclass
    ] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())',
            relation);
    END LOOP;
END $$;

CREATE POLICY triage_audit_private ON audit.audit_event AS RESTRICTIVE
    FOR SELECT TO qisha_app USING (event_type NOT IN
        ('triage.labelled', 'feedback.text_viewed', 'nlp.activation_refused'));

CREATE FUNCTION decision.require_feedback_authority(
    p_session_proof text, p_program_id uuid, p_cohort_id uuid
) RETURNS TABLE (tenant_id uuid, user_id uuid)
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(p_session_proof);
    IF NOT FOUND OR actor.active_role IS DISTINCT FROM 'MEOfficer'
        OR NOT EXISTS (
            SELECT 1 FROM int001_private.session_scope(
                actor.tenant_id, actor.session_id, p_program_id, p_cohort_id, NULL)
        )
        OR NOT EXISTS (
            SELECT 1 FROM app.int001_staff_assignments(p_session_proof) AS staff
            WHERE (staff.tenant_id, staff.user_id, staff.program_id, staff.cohort_id)
                = (actor.tenant_id, actor.user_id, p_program_id, p_cohort_id)
              AND staff.group_id IS NULL AND staff.duty = 'me'
        ) THEN
        RAISE EXCEPTION 'Feedback authority required' USING ERRCODE = '42501';
    END IF;
    RETURN QUERY SELECT actor.tenant_id, actor.user_id;
END $$;

CREATE FUNCTION app.m07_read_feedback(
    p_session_proof text, p_program_id uuid, p_cohort_id uuid, p_response_id uuid DEFAULT NULL
) RETURNS TABLE (id uuid, cohort_id uuid, redacted_text text, version bigint,
                 label_kind text, theme_code text, taxonomy_version text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    SELECT * INTO actor FROM decision.require_feedback_authority(
        p_session_proof, p_program_id, p_cohort_id);
    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, policy_version
    ) VALUES (
        actor.tenant_id, gen_random_uuid()::text, clock_timestamp(),
        'feedback.text_viewed', actor.user_id::text, 'MEOfficer',
        'R14', coalesce(p_response_id, p_cohort_id)::text, 'R', 'permitted',
        'qisha-access-matrix-1.0.0'
    );
    IF NOT FOUND THEN
        RAISE EXCEPTION 'audit_unavailable';
    END IF;
    PERFORM 1 FROM decision.require_feedback_authority(p_session_proof, p_program_id, p_cohort_id);
    RETURN QUERY
    SELECT response.id, response.cohort_id, response.redacted_text, response.version,
           latest.label_kind, latest.theme_code, latest.taxonomy_version
    FROM decision.feedback_response AS response
    LEFT JOIN LATERAL (
        SELECT label.label_kind, label.theme_code, label.taxonomy_version FROM decision.triage_label AS label
        WHERE (label.tenant_id, label.response_id) = (response.tenant_id, response.id)
        ORDER BY label.response_version DESC LIMIT 1
    ) AS latest ON true
    WHERE (response.tenant_id, response.program_id, response.cohort_id)
        = (actor.tenant_id, p_program_id, p_cohort_id)
      AND (p_response_id IS NULL OR response.id = p_response_id)
      AND response.redaction_status = 'redacted' AND response.response_state = 'responded'
    ORDER BY response.id;
END $$;

CREATE FUNCTION app.m07_label_feedback(
    p_session_proof text, p_csrf_proof text, p_program_id uuid, p_cohort_id uuid,
    p_response_id uuid, p_label_kind text, p_theme_code text, p_taxonomy_version text,
    p_idempotency_key uuid, p_expected_version bigint
) RETURNS TABLE (label_id uuid, label_kind text, theme_code text, taxonomy_version text,
                 labelled_at timestamptz, label_source text, replayed boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE response decision.feedback_response;
DECLARE command decision.triage_command;
DECLARE label decision.triage_label;
BEGIN
    SELECT * INTO actor FROM decision.require_feedback_authority(
        p_session_proof, p_program_id, p_cohort_id);
    IF app.int001_csrf_valid(p_session_proof, p_csrf_proof) IS NOT TRUE THEN
        RAISE EXCEPTION 'Feedback authority required' USING ERRCODE = '42501';
    END IF;
    IF p_expected_version IS NULL OR p_expected_version < 1
        OR p_idempotency_key IS NULL OR p_taxonomy_version IS NULL THEN
        RAISE EXCEPTION 'invalid_request' USING ERRCODE = '22023';
    END IF;

    IF p_label_kind IS NULL OR p_label_kind NOT IN ('theme', 'unclear', 'no_applicable_theme')
        OR (p_label_kind = 'theme') IS DISTINCT FROM (p_theme_code IS NOT NULL) THEN
        RAISE EXCEPTION 'invalid_request' USING ERRCODE = '22023';
    END IF;

    -- Serialize the same principal/key even when requests target different responses.
    PERFORM pg_advisory_xact_lock(hashtextextended(
        actor.tenant_id::text || ':' || actor.user_id::text || ':' || p_idempotency_key, 7));
    SELECT * INTO response FROM decision.feedback_response AS item
    WHERE (item.tenant_id, item.id, item.program_id, item.cohort_id)
        = (actor.tenant_id, p_response_id, p_program_id, p_cohort_id)
      AND item.redaction_status = 'redacted' AND item.response_state = 'responded'
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'not_found' USING ERRCODE = 'P0002';
    END IF;

    PERFORM 1 FROM decision.require_feedback_authority(p_session_proof, p_program_id, p_cohort_id);
    SELECT * INTO command FROM decision.triage_command AS request
    WHERE (request.tenant_id, request.classifier_id, request.idempotency_key)
        = (actor.tenant_id, actor.user_id, p_idempotency_key);
    IF FOUND THEN
        IF command.expires_at <= clock_timestamp() THEN
            RAISE EXCEPTION 'idempotency_expired' USING ERRCODE = '23505';
        END IF;
        IF (command.response_id, command.label_kind, command.theme_code, command.taxonomy_version, command.expected_version)
            IS DISTINCT FROM (p_response_id, p_label_kind, p_theme_code, p_taxonomy_version, p_expected_version) THEN
            RAISE EXCEPTION 'idempotency_conflict' USING ERRCODE = '23505';
        END IF;
        RETURN QUERY
        SELECT saved.id, saved.label_kind, saved.theme_code, saved.taxonomy_version,
               saved.labelled_at, saved.label_source, true
        FROM decision.triage_label AS saved
        WHERE (saved.tenant_id, saved.id) = (actor.tenant_id, command.label_id);
        RETURN;
    END IF;
    IF response.version <> p_expected_version THEN
        RAISE EXCEPTION 'version_conflict' USING ERRCODE = 'P0001';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM decision.theme_taxonomy_version AS taxonomy
        WHERE (taxonomy.tenant_id, taxonomy.version_id) = (actor.tenant_id, p_taxonomy_version)
          AND taxonomy.approved
        FOR SHARE
    ) THEN
        RAISE EXCEPTION 'taxonomy_not_approved' USING ERRCODE = '23514';
    END IF;
    IF p_label_kind = 'theme' AND NOT EXISTS (
        SELECT 1 FROM decision.theme_taxonomy_theme AS theme
        WHERE (theme.tenant_id, theme.version_id, theme.theme_code)
            = (actor.tenant_id, p_taxonomy_version, p_theme_code)
        FOR SHARE
    ) THEN
        RAISE EXCEPTION 'theme_not_in_taxonomy' USING ERRCODE = '23514';
    END IF;

    INSERT INTO decision.triage_label (
        tenant_id, response_id, response_version, label_kind, theme_code, taxonomy_version, classifier_id
    ) VALUES (
        actor.tenant_id, response.id, response.version + 1, p_label_kind, p_theme_code, p_taxonomy_version, actor.user_id
    ) RETURNING * INTO label;
    -- Local L2 uses the five-minute scoped-command precedent. A production
    -- binder must use the released replay policy. Expired keys stay terminal.
    INSERT INTO decision.triage_command (
        tenant_id, classifier_id, idempotency_key, expires_at, response_id, label_kind, theme_code,
        taxonomy_version, expected_version, label_id
    ) VALUES (
        actor.tenant_id, actor.user_id, p_idempotency_key, clock_timestamp() + interval '5 minutes',
        response.id, p_label_kind, p_theme_code,
        p_taxonomy_version, p_expected_version, label.id
    );
    UPDATE decision.feedback_response AS item SET version = label.response_version
    WHERE (item.tenant_id, item.id) = (actor.tenant_id, response.id);
    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, policy_version,
        before_reference, after_reference, versions
    ) VALUES (
        actor.tenant_id, gen_random_uuid()::text, clock_timestamp(), 'triage.labelled',
        actor.user_id::text, 'MEOfficer', 'R15', response.id::text, 'C',
        'succeeded', 'qisha-access-matrix-1.0.0', response.version::text, label.id::text,
        ARRAY[p_taxonomy_version]
    );
    IF NOT FOUND THEN
        RAISE EXCEPTION 'audit_unavailable';
    END IF;
    RETURN QUERY SELECT label.id, label.label_kind, label.theme_code, label.taxonomy_version,
                        label.labelled_at, label.label_source, false;
END $$;

REVOKE ALL ON FUNCTION decision.require_feedback_authority(text, uuid, uuid) FROM PUBLIC;
REVOKE ALL ON FUNCTION app.m07_read_feedback(text, uuid, uuid, uuid),
    app.m07_label_feedback(text, text, uuid, uuid, uuid, text, text, text, uuid, bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m07_read_feedback(text, uuid, uuid, uuid),
    app.m07_label_feedback(text, text, uuid, uuid, uuid, text, text, text, uuid, bigint) TO qisha_app;
RESET ROLE;
