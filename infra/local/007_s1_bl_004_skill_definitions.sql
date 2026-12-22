-- Local L2 skill-only definition slice. Apply with psql -1 on the disposable
-- F05-03 loopback database, after the INT-001, roster and M12 migrations.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE SCHEMA IF NOT EXISTS defs AUTHORIZATION qisha_f05_03_owner;
ALTER SCHEMA defs OWNER TO qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;

CREATE TABLE defs.skill_version (
    kind text NOT NULL DEFAULT 'skills' CHECK (
        kind IN ('skills', 'instruments', 'skill-maps', 'targets', 'attempt-policies')
    ),
    supersedes_id uuid,
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid,
    group_id uuid,
    namespace text NOT NULL CHECK (length(namespace) BETWEEN 1 AND 60),
    code text NOT NULL CHECK (length(code) BETWEEN 1 AND 60),
    def_version text NOT NULL CHECK (length(def_version) BETWEEN 1 AND 20),
    status text NOT NULL CHECK (status IN ('draft', 'submitted', 'approved', 'retired', 'rejected')),
    content jsonb NOT NULL,
    content_canonical text NOT NULL,
    content_sha256 text CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    drafted_by uuid NOT NULL,
    approved_by uuid,
    version integer NOT NULL CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, supersedes_id) REFERENCES defs.skill_version(tenant_id, id),
    UNIQUE NULLS NOT DISTINCT (
        tenant_id, program_id, cohort_id, group_id, kind, namespace, code, def_version
    ),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program(tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id)
        REFERENCES core.cohort(tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id)
        REFERENCES core.cohort_group(tenant_id, program_id, cohort_id, id),
    CHECK (group_id IS NULL OR cohort_id IS NOT NULL),
    CHECK (content = content_canonical::jsonb),
    CHECK (
        (status IN ('draft', 'submitted', 'rejected') AND approved_by IS NULL AND content_sha256 IS NULL)
        OR (status IN ('approved', 'retired') AND approved_by IS NOT NULL AND content_sha256 IS NOT NULL
            AND approved_by <> drafted_by)
    )
);

-- ISO dates are ordered as YYYYMMDD. Half-open windows allow adjacent targets.
ALTER TABLE defs.skill_version ADD CONSTRAINT approved_target_window
    EXCLUDE USING gist (
        tenant_id WITH =, program_id WITH =,
        (coalesce(cohort_id, '00000000-0000-0000-0000-000000000000'::uuid)) WITH =,
        (coalesce(group_id, '00000000-0000-0000-0000-000000000000'::uuid)) WITH =,
        ((content->>'skill_version_id')::uuid) WITH =,
        (int4range(replace(content->>'valid_from', '-', '')::integer,
                   replace(content->>'valid_until', '-', '')::integer, '[)')) WITH &&
    ) WHERE (kind = 'targets' AND status = 'approved');

CREATE TABLE defs.definition_justification (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    skill_id uuid NOT NULL,
    audit_ref text NOT NULL,
    skill_version integer NOT NULL CHECK (skill_version > 1),
    note text NOT NULL CHECK (char_length(note) BETWEEN 1 AND 1000
        AND note ~ '[^[:space:]]' AND note !~ '[[:cntrl:]]'),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, skill_id, skill_version),
    FOREIGN KEY (tenant_id, skill_id) REFERENCES defs.skill_version(tenant_id, id),
    FOREIGN KEY (tenant_id, audit_ref) REFERENCES audit.audit_event(tenant_id, id)
        DEFERRABLE INITIALLY DEFERRED
);

-- Deployment-wide M15 catalogue released by the Product Owner for S1-BL-004 Batch 1.
CREATE TABLE defs.definition_reason_code (
    catalogue_id text NOT NULL CHECK (catalogue_id = 'm15.skill_definition_decision'),
    catalogue_version text NOT NULL CHECK (catalogue_version IN ('1.0.0', '1.1.0')),
    kind text NOT NULL DEFAULT 'skills' CHECK (kind IN ('skills', 'instruments', 'skill-maps', 'targets', 'attempt-policies')),
    status text NOT NULL CHECK (status IN ('submitted', 'approved', 'rejected', 'retired')),
    code text NOT NULL CHECK (code COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
    label_en text NOT NULL CHECK (btrim(label_en) <> ''),
    label_ar text NOT NULL CHECK (btrim(label_ar) <> ''),
    decision_reference text NOT NULL CHECK (btrim(decision_reference) <> ''),
    active boolean NOT NULL,
    PRIMARY KEY (kind, status, code)
);

INSERT INTO defs.definition_reason_code (
    catalogue_id, catalogue_version, status, code, label_en, label_ar, decision_reference, active
) VALUES
    ('m15.skill_definition_decision', '1.0.0', 'submitted', 'skill_ready_for_review',
     'Ready for review', 'جاهز للمراجعة', 'PR29-PO-functional-approval', true),
    ('m15.skill_definition_decision', '1.0.0', 'approved', 'skill_meets_review_requirements',
     'Meets the review requirements', 'يستوفي متطلبات المراجعة', 'PR29-PO-functional-approval', true);

-- Release 1.1.0 is the approved PR #30 slice of the consolidated catalogue.
INSERT INTO defs.definition_reason_code (
    catalogue_id, catalogue_version, kind, status, code, label_en, label_ar, decision_reference, active
)
SELECT 'm15.skill_definition_decision', '1.1.0', kind, status, code, label_en, label_ar,
       'PR30-PO-functional-approval', true
FROM (VALUES
    ('submitted', 'definition_ready_for_review', 'Ready for review', 'جاهز للمراجعة',
        ARRAY['instruments','skill-maps','targets','attempt-policies']),
    ('approved', 'definition_meets_review_requirements', 'Meets review requirements', 'يستوفي متطلبات المراجعة',
        ARRAY['instruments','skill-maps','targets','attempt-policies']),
    ('rejected', 'definition_requires_revision', 'Requires revision', 'يتطلب المراجعة والتعديل',
        ARRAY['skills','instruments','skill-maps','targets']),
    ('retired', 'definition_no_longer_in_use', 'No longer in use', 'لم يعد قيد الاستخدام',
        ARRAY['skills','instruments','skill-maps','targets'])
) AS entries(status, code, label_en, label_ar, kinds)
CROSS JOIN LATERAL unnest(kinds) AS names(kind);

CREATE TABLE defs.definition_approval (
    tenant_id uuid NOT NULL,
    artifact_type text NOT NULL CHECK (artifact_type IN ('skills', 'instruments', 'skill-maps', 'targets', 'attempt-policies')),
    artifact_id uuid NOT NULL,
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    drafted_by uuid NOT NULL,
    approved_by uuid NOT NULL,
    audit_ref text NOT NULL,
    PRIMARY KEY (tenant_id, artifact_type, artifact_id),
    CHECK (drafted_by <> approved_by),
    FOREIGN KEY (tenant_id, artifact_id) REFERENCES defs.skill_version(tenant_id, id),
    FOREIGN KEY (tenant_id, audit_ref) REFERENCES audit.audit_event(tenant_id, id)
);

CREATE TABLE defs.definition_replay (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    actor_id uuid NOT NULL,
    auth_epoch bigint NOT NULL CHECK (auth_epoch > 0),
    operation text NOT NULL CHECK (operation IN ('D-02', 'D-09')),
    key_digest bytea NOT NULL CHECK (octet_length(key_digest) = 32),
    request_digest bytea NOT NULL CHECK (octet_length(request_digest) = 32),
    resource_id uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, actor_id, auth_epoch, operation, key_digest),
    FOREIGN KEY (tenant_id, resource_id) REFERENCES defs.skill_version(tenant_id, id)
);

CREATE FUNCTION app.guard_skill_definition_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Skill definition versions cannot be deleted' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.status <> 'draft' OR NEW.version <> 1
           OR NEW.content_sha256 IS NOT NULL OR NEW.approved_by IS NOT NULL THEN
            RAISE EXCEPTION 'Skill versions must begin as drafts' USING ERRCODE = '23514';
        END IF;
        RETURN NEW;
    END IF;
    IF (OLD.kind, OLD.supersedes_id) IS DISTINCT FROM (NEW.kind, NEW.supersedes_id)
       OR (NEW.tenant_id, NEW.id, NEW.program_id, NEW.cohort_id, NEW.group_id,
           NEW.namespace, NEW.code, NEW.def_version, NEW.drafted_by)
          IS DISTINCT FROM
          (OLD.tenant_id, OLD.id, OLD.program_id, OLD.cohort_id, OLD.group_id,
           OLD.namespace, OLD.code, OLD.def_version, OLD.drafted_by)
       OR NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'Skill definition version is immutable or stale' USING ERRCODE = '23514';
    END IF;
    IF OLD.status = 'draft' AND NEW.status = 'draft' THEN
        IF NEW.approved_by IS NOT NULL OR NEW.content_sha256 IS NOT NULL THEN
            RAISE EXCEPTION 'Drafts cannot carry approval data' USING ERRCODE = '23514';
        END IF;
    ELSIF OLD.status = 'draft' AND NEW.status = 'submitted' THEN
        IF NEW.content IS DISTINCT FROM OLD.content
           OR NEW.content_canonical IS DISTINCT FROM OLD.content_canonical
           OR NEW.approved_by IS NOT NULL OR NEW.content_sha256 IS NOT NULL THEN
            RAISE EXCEPTION 'Submission cannot change skill content' USING ERRCODE = '23514';
        END IF;
    ELSIF (OLD.status, NEW.status) IN (('submitted', 'rejected'), ('approved', 'retired')) THEN
        IF (NEW.content, NEW.content_canonical, NEW.approved_by, NEW.content_sha256)
           IS DISTINCT FROM (OLD.content, OLD.content_canonical, OLD.approved_by, OLD.content_sha256) THEN
            RAISE EXCEPTION 'Decision cannot change content or approval' USING ERRCODE = '23514';
        END IF;
    ELSIF OLD.status = 'submitted' AND NEW.status = 'approved' THEN
        IF NEW.content_sha256 <> encode(sha256(convert_to(NEW.content_canonical, 'UTF8')), 'hex') THEN
            RAISE EXCEPTION 'Definition fingerprint mismatch' USING ERRCODE = '23514';
        END IF;
        IF NEW.content IS DISTINCT FROM OLD.content
           OR NEW.content_canonical IS DISTINCT FROM OLD.content_canonical
           OR NEW.content_sha256 IS NULL OR NEW.approved_by IS NULL
           OR NEW.approved_by = NEW.drafted_by THEN
            RAISE EXCEPTION 'Approval must preserve content and independent authorship'
                USING ERRCODE = '23514';
        END IF;
    ELSE
        RAISE EXCEPTION 'Invalid skill definition state transition' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER skill_definition_version_guard
    BEFORE INSERT OR UPDATE OR DELETE ON defs.skill_version
    FOR EACH ROW EXECUTE FUNCTION app.guard_skill_definition_version();

CREATE FUNCTION defs.review_purpose(kind text, operation text, exact_group uuid) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT CASE
        WHEN exact_group IS NOT NULL AND kind = 'skills' AND operation IN ('detail','approve')
            THEN 'r07_skill_group_review'
        WHEN (exact_group IS NOT NULL OR kind = 'attempt-policies')
             AND int001_private.definition_review_purpose('m04:' || kind || ':' || operation)
            THEN 'm04:' || kind || ':' || operation
    END;
$$;

CREATE FUNCTION app.require_skill_definition_approval() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM defs.definition_approval AS approval
        JOIN audit.audit_event AS event
            ON (event.tenant_id, event.id) = (approval.tenant_id, approval.audit_ref)
        WHERE (approval.tenant_id, approval.artifact_type, approval.artifact_id,
               approval.content_sha256, approval.drafted_by, approval.approved_by)
            = (NEW.tenant_id, NEW.kind, NEW.id, NEW.content_sha256,
               NEW.drafted_by, NEW.approved_by)
          AND event.event_type = 'definition.approved'
          AND event.actor_id = NEW.approved_by::text
          AND event.actor_role = 'ExpertApprover'
          AND event.resource_type = CASE WHEN NEW.kind IN ('instruments', 'attempt-policies')
              THEN 'R08' ELSE 'R07' END
          AND event.resource_id = NEW.id::text
          AND event.action = 'A'
          AND event.outcome = 'succeeded'
          AND event.before_reference = NEW.id::text || ':' || (NEW.version - 1)::text
          AND event.after_reference = NEW.id::text || ':' || NEW.version::text
          AND event.coi_result = 'independent'
          AND (defs.review_purpose(NEW.kind, 'approve', NEW.group_id) IS NULL
              OR int001_private.definition_review_matches(
                  NEW.tenant_id,NEW.program_id,NEW.cohort_id,NEW.group_id,NEW.approved_by,
                  NEW.drafted_by,event.occurred_at,event.versions,defs.review_purpose(NEW.kind, 'approve', NEW.group_id)
              ))
    ) THEN
        RAISE EXCEPTION 'Approved skill version requires its immutable approval record'
            USING ERRCODE = '23514';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER skill_definition_approval_required
    AFTER INSERT OR UPDATE ON defs.skill_version
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.status = 'approved')
    EXECUTE FUNCTION app.require_skill_definition_approval();

CREATE FUNCTION app.reject_skill_definition_audit_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION 'M12 audit events are append-only' USING ERRCODE = '42501';
END;
$$;

CREATE TRIGGER skill_definition_approval_immutable
    BEFORE UPDATE OR DELETE ON defs.definition_approval
    FOR EACH ROW EXECUTE FUNCTION app.reject_skill_definition_audit_change();
CREATE TRIGGER skill_definition_justification_immutable
    BEFORE UPDATE OR DELETE ON defs.definition_justification
    FOR EACH ROW EXECUTE FUNCTION app.reject_skill_definition_audit_change();

ALTER TABLE defs.skill_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.skill_version FORCE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_approval ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_approval FORCE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_replay ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_replay FORCE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_justification ENABLE ROW LEVEL SECURITY;
ALTER TABLE defs.definition_justification FORCE ROW LEVEL SECURITY;

CREATE POLICY skill_version_app ON defs.skill_version TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY definition_approval_app ON defs.definition_approval TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY definition_replay_app ON defs.definition_replay TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY audit_event_app_read ON audit.audit_event FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
CREATE POLICY audit_event_app_record ON audit.audit_event FOR INSERT TO qisha_app
    WITH CHECK (tenant_id = app.current_tenant() AND justification_ref IS NULL AND (
        (event_type = 'access.decision' AND outcome IN ('permitted', 'denied'))
        OR (event_type = 'definition.write_denied' AND outcome = 'denied')
        OR (event_type = 'definition.replayed' AND outcome = 'succeeded')
    ));

CREATE POLICY skill_version_command ON defs.skill_version TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY definition_approval_command ON defs.definition_approval TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY definition_replay_command ON defs.definition_replay TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY definition_justification_command ON defs.definition_justification TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());

GRANT USAGE ON SCHEMA defs, audit TO qisha_app;
GRANT SELECT ON defs.skill_version, defs.definition_approval, defs.definition_replay TO qisha_app;
GRANT SELECT ON defs.definition_reason_code TO qisha_app;
GRANT SELECT, INSERT ON audit.audit_event TO qisha_app;

CREATE FUNCTION app.m04_definition_review_current(
    p_session_proof text, p_program uuid, p_cohort uuid, p_group uuid,
    p_definition_id uuid, p_kind text, p_operation text, p_published boolean
) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE definition defs.skill_version;
DECLARE purpose text := defs.review_purpose(p_kind, p_operation, p_group);
DECLARE grant_ref uuid;
DECLARE result_status text := CASE p_operation WHEN 'approve' THEN 'approved'
    WHEN 'reject' THEN 'rejected' WHEN 'retire' THEN 'retired' END;
DECLARE audit_prefix text := CASE WHEN purpose = 'r07_skill_group_review' THEN 'r07_group_review'
    ELSE purpose END;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(p_session_proof);
    IF NOT FOUND OR actor.active_role <> 'ExpertApprover' OR p_published IS NULL OR purpose IS NULL THEN
        RETURN false;
    END IF;
    SELECT * INTO definition FROM defs.skill_version AS s
    WHERE (s.tenant_id,s.id,s.program_id,s.cohort_id,s.kind)
        = (actor.tenant_id,p_definition_id,p_program,p_cohort,p_kind)
      AND s.group_id IS NOT DISTINCT FROM p_group;
    IF NOT FOUND THEN RETURN false; END IF;
    grant_ref := int001_private.definition_review_ref(actor.tenant_id,actor.user_id,actor.auth_epoch,actor.session_id,
        p_program,p_cohort,p_group,definition.drafted_by,purpose);
    IF grant_ref IS NULL THEN RETURN false; END IF;
    IF NOT p_published THEN
        RETURN definition.status = CASE WHEN p_operation = 'retire' THEN 'approved' ELSE 'submitted' END;
    END IF;
    RETURN definition.status = result_status AND actor.fresh_step_up AND EXISTS (
        SELECT 1 FROM audit.audit_event AS event
        WHERE event.tenant_id = actor.tenant_id AND event.resource_id = definition.id::text
          AND event.event_type = 'definition.' || result_status AND event.action = 'A'
          AND event.outcome = 'succeeded' AND event.actor_id = actor.user_id::text
          AND event.after_reference = definition.id::text || ':' || definition.version::text
          AND event.versions[1] = audit_prefix || ':' || grant_ref::text
    );
END;
$$;
REVOKE ALL ON FUNCTION app.m04_definition_review_current(text,uuid,uuid,uuid,uuid,text,text,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m04_definition_review_current(text,uuid,uuid,uuid,uuid,text,text,boolean) TO qisha_app;

CREATE FUNCTION defs.require_skill_authority(
    p_session_proof text, p_csrf_proof text, p_program_id uuid, p_cohort_id uuid,
    p_group_id uuid, p_approve boolean, p_drafter uuid DEFAULT NULL, p_kind text DEFAULT 'skills', p_operation text DEFAULT NULL
) RETURNS TABLE (tenant_id uuid, user_id uuid, auth_epoch bigint, active_role text, grant_ref uuid)
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE group_ref uuid;
DECLARE review_purpose text := CASE WHEN p_approve THEN defs.review_purpose(p_kind,p_operation,p_group_id) END;
BEGIN
    -- The canonical session lock shares the authority fence with revocation.
    SELECT * INTO actor FROM app.lock_int001_session(p_session_proof);
    IF NOT FOUND
        OR app.int001_csrf_valid(p_session_proof, p_csrf_proof) IS NOT TRUE
        OR (p_approve AND p_kind = 'attempt-policies' AND review_purpose IS NULL)
        OR actor.active_role <> (CASE WHEN p_approve THEN 'ExpertApprover'
            WHEN p_kind = 'attempt-policies' THEN 'MEOfficer' ELSE 'Trainer' END)
        OR (p_approve AND actor.fresh_step_up IS NOT TRUE)
        OR NOT EXISTS (
            SELECT 1 FROM int001_private.session_scope(
                actor.tenant_id, actor.session_id, p_program_id, p_cohort_id, p_group_id
            )
        )
        OR (review_purpose IS NULL AND NOT EXISTS (
            SELECT 1 FROM app.int001_staff_assignments(p_session_proof) AS staff
            WHERE (staff.tenant_id, staff.user_id, staff.program_id)
                    = (actor.tenant_id, actor.user_id, p_program_id)
              AND staff.cohort_id IS NOT DISTINCT FROM p_cohort_id
              AND staff.group_id IS NOT DISTINCT FROM p_group_id
            AND staff.duty = (CASE WHEN p_approve THEN 'reviewer' WHEN p_kind = 'attempt-policies' THEN 'me' ELSE 'trainer' END)
        )) THEN
        RAISE EXCEPTION 'Current skill definition authority is required' USING ERRCODE = '42501';
    END IF;
    IF review_purpose IS NOT NULL THEN
        group_ref := int001_private.definition_review_ref(actor.tenant_id,actor.user_id,actor.auth_epoch,actor.session_id,
            p_program_id,p_cohort_id,p_group_id,p_drafter,review_purpose);
        IF group_ref IS NULL THEN
            RAISE EXCEPTION 'Current skill definition authority is required' USING ERRCODE = '42501';
        END IF;
    END IF;
    RETURN QUERY SELECT actor.tenant_id, actor.user_id, actor.auth_epoch, actor.active_role, group_ref;
END;
$$;

CREATE FUNCTION defs.checked_skill_content(p_canonical text) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE content jsonb := p_canonical::jsonb;
DECLARE field text;
BEGIN
    IF jsonb_typeof(content) IS DISTINCT FROM 'object' THEN
        RAISE EXCEPTION 'Invalid skill content' USING ERRCODE = '23514';
    END IF;
    FOREACH field IN ARRAY ARRAY['outcome_ar', 'outcome_en', 'title_ar', 'title_en'] LOOP
        IF jsonb_typeof(content -> field) IS DISTINCT FROM 'string'
            OR content ->> field !~ '[^[:space:]]'
            OR content ->> field ~ '[[:cntrl:]]'
            OR char_length(content ->> field) > (CASE WHEN field LIKE 'title_%' THEN 200 ELSE 2000 END) THEN
            RAISE EXCEPTION 'Invalid skill content' USING ERRCODE = '23514';
        END IF;
    END LOOP;
    IF p_canonical IS DISTINCT FROM (
        SELECT '{' || string_agg(to_json(item.key)::text || ':' || item.value::text, ','
                                 ORDER BY item.key COLLATE "C") || '}'
        FROM jsonb_each(content) AS item
        HAVING count(*) = 4
    ) THEN
        RAISE EXCEPTION 'Invalid canonical skill content' USING ERRCODE = '23514';
    END IF;
    RETURN content;
END;
$$;

CREATE FUNCTION defs.checked_definition_content(p_kind text, p_canonical text) RETURNS jsonb
LANGUAGE plpgsql IMMUTABLE SET search_path = pg_catalog AS $$
DECLARE content jsonb := p_canonical::jsonb;
DECLARE item jsonb;
DECLARE required text[];
DECLARE fields text[];
DECLARE id_pattern constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
BEGIN
    IF p_kind = 'skills' THEN
        RETURN defs.checked_skill_content(p_canonical);
    END IF;
    IF jsonb_typeof(content) IS DISTINCT FROM 'object' OR octet_length(p_canonical) > 131072 THEN
        RAISE EXCEPTION 'Invalid definition content' USING ERRCODE = '23514';
    END IF;
    CASE p_kind
        WHEN 'instruments' THEN
            required := CASE WHEN content ? 'raw_unit'
                THEN ARRAY['measurement_type', 'items', 'raw_unit']
                ELSE ARRAY['measurement_type', 'items', 'scale_l', 'scale_u'] END;
        WHEN 'skill-maps' THEN
            required := ARRAY['instrument_version_id', 'skill_version_id', 'items', 'coverage_threshold'];
        WHEN 'targets' THEN
            required := ARRAY['map_version_id', 'skill_version_id', 'instrument_version_id',
                              'value', 'valid_from', 'valid_until'];
        WHEN 'attempt-policies' THEN
            required := ARRAY['instrument_version_id', 'selection_rule'];
        ELSE
            RAISE EXCEPTION 'Invalid definition kind' USING ERRCODE = '23514';
    END CASE;
    IF NOT content ?& required OR content - required <> '{}'::jsonb
        OR EXISTS (SELECT 1 FROM unnest(required) AS key
                   WHERE key LIKE '%_id' AND (content->>key ~ id_pattern) IS NOT TRUE) THEN
        RAISE EXCEPTION 'Invalid definition fields' USING ERRCODE = '23514';
    END IF;
    IF p_kind = 'instruments' THEN
        IF (content->>'measurement_type' IN
            ('knowledge', 'observed_performance', 'self_report', 'satisfaction', 'unclassified')) IS NOT TRUE
            OR (CASE WHEN content ? 'raw_unit'
                THEN (content->>'raw_unit' COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,39}$') IS NOT TRUE
                ELSE NOT (jsonb_typeof(content->'scale_l') = 'number'
                    AND jsonb_typeof(content->'scale_u') = 'number'
                    AND (content->>'scale_l')::numeric >= -1000000000000
                    AND (content->>'scale_u')::numeric <= 1000000000000
                    AND (content->>'scale_l')::numeric < (content->>'scale_u')::numeric) END) THEN
            RAISE EXCEPTION 'Invalid instrument scale' USING ERRCODE = '23514';
        END IF;
    ELSIF p_kind = 'skill-maps' THEN
        IF (jsonb_typeof(content->'coverage_threshold') = 'number'
            AND (content->>'coverage_threshold')::numeric BETWEEN 0 AND 100) IS NOT TRUE THEN
            RAISE EXCEPTION 'Invalid coverage threshold' USING ERRCODE = '23514';
        END IF;
    ELSIF p_kind = 'targets' THEN
        IF (jsonb_typeof(content->'value') = 'number'
            AND (content->>'value')::numeric BETWEEN 0 AND 100
            AND content->>'valid_from' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND content->>'valid_until' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
            AND (content->>'valid_from')::date < (content->>'valid_until')::date) IS NOT TRUE THEN
            RAISE EXCEPTION 'Invalid target window' USING ERRCODE = '23514';
        END IF;
    ELSIF content->>'selection_rule' IS DISTINCT FROM 'first_valid' THEN
        RAISE EXCEPTION 'Invalid attempt selection' USING ERRCODE = '23514';
    END IF;
    IF content ? 'items' THEN
        fields := CASE WHEN p_kind = 'instruments' THEN ARRAY['item_version_id', 'def_version']
            ELSE ARRAY['item_version_id', 'weight'] END;
        IF jsonb_typeof(content->'items') IS DISTINCT FROM 'array'
            OR jsonb_array_length(content->'items') NOT BETWEEN 1 AND 500 THEN
            RAISE EXCEPTION 'Invalid definition items' USING ERRCODE = '23514';
        END IF;
        FOR item IN SELECT value FROM jsonb_array_elements(content->'items') LOOP
            IF jsonb_typeof(item) IS DISTINCT FROM 'object'
                OR NOT item ?& fields OR item - fields <> '{}'::jsonb
                OR (item->>'item_version_id' ~ id_pattern) IS NOT TRUE
                OR (CASE WHEN p_kind = 'instruments'
                    THEN (item->>'def_version' COLLATE "C" ~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,19}$') IS NOT TRUE
                    ELSE (jsonb_typeof(item->'weight') = 'string'
                        AND length(item->>'weight') <= 40
                        AND item->>'weight' ~ '^[0-9]+([.][0-9]+)?$'
                        AND (item->>'weight')::numeric > 0
                        AND (item->>'weight')::numeric <= 1000000000000) IS NOT TRUE END) THEN
                RAISE EXCEPTION 'Invalid definition item' USING ERRCODE = '23514';
            END IF;
        END LOOP;
        IF (SELECT count(DISTINCT value->>'item_version_id') FROM jsonb_array_elements(content->'items'))
                <> jsonb_array_length(content->'items') THEN
            RAISE EXCEPTION 'Duplicate definition items' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN content;
END;
$$;

CREATE FUNCTION defs.batch2_links_current(row_to_check defs.skill_version) RETURNS boolean
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE ref record;
DECLARE linked defs.skill_version;
DECLARE instrument jsonb;
BEGIN
    IF row_to_check.kind = 'instruments' THEN
        RETURN NOT EXISTS (
            SELECT 1 FROM defs.skill_version AS existing
            CROSS JOIN LATERAL jsonb_array_elements(existing.content->'items') AS old_item
            CROSS JOIN LATERAL jsonb_array_elements(row_to_check.content->'items') AS new_item
            WHERE (existing.tenant_id, existing.program_id, existing.kind)
                = (row_to_check.tenant_id, row_to_check.program_id, 'instruments')
              AND (existing.cohort_id, existing.group_id) IS NOT DISTINCT FROM
                  (row_to_check.cohort_id, row_to_check.group_id)
              AND existing.status IN ('approved', 'retired')
              AND old_item->>'item_version_id' = new_item->>'item_version_id'
              AND old_item <> new_item
        );
    END IF;
    FOR ref IN SELECT * FROM (VALUES ('instruments', 'instrument_version_id'),
          ('skills', 'skill_version_id'), ('skill-maps', 'map_version_id')) AS v(kind, field)
    LOOP
        IF NOT row_to_check.content ? ref.field THEN CONTINUE; END IF;
        SELECT * INTO linked FROM defs.skill_version AS source
        WHERE (source.tenant_id, source.program_id, source.id, source.kind, source.status)
            = (row_to_check.tenant_id, row_to_check.program_id,
               (row_to_check.content->>ref.field)::uuid, ref.kind, 'approved')
          AND (source.cohort_id, source.group_id) IS NOT DISTINCT FROM
              (row_to_check.cohort_id, row_to_check.group_id)
          AND source.content_sha256 = encode(sha256(convert_to(source.content_canonical, 'UTF8')), 'hex');
        IF NOT FOUND THEN RETURN false; END IF;
        IF ref.kind = 'instruments' THEN
            instrument := linked.content;
        ELSIF ref.kind = 'skill-maps' AND (
            linked.content->>'skill_version_id', linked.content->>'instrument_version_id'
        ) IS DISTINCT FROM (
            row_to_check.content->>'skill_version_id', row_to_check.content->>'instrument_version_id'
        ) THEN
            RETURN false;
        END IF;
    END LOOP;
    IF row_to_check.kind IN ('skill-maps', 'targets')
       AND ((instrument->>'measurement_type' IN ('knowledge', 'observed_performance')
             AND instrument ? 'scale_l') IS NOT TRUE) THEN
        RETURN false;
    END IF;
    RETURN row_to_check.kind <> 'skill-maps' OR NOT EXISTS (
        SELECT 1 FROM jsonb_array_elements(row_to_check.content->'items') AS item
        WHERE NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(instrument->'items') AS available
            WHERE available->>'item_version_id' = item->>'item_version_id'
        )
    );
END;
$$;

-- The PostgreSQL M12 projection accepts transition events only through this
-- private append path. The command supplies facts derived from locked state.
CREATE FUNCTION audit.append_skill_transition(
    p_tenant_id uuid, p_actor_id uuid, p_actor_role text, p_skill_id uuid,
    p_previous_version integer, p_target_status text, p_reason_code text,
    p_justification_ref uuid, p_event_id text, p_request_id text, p_grant_ref uuid DEFAULT NULL,
    p_kind text DEFAULT 'skills', p_review_purpose text DEFAULT NULL, p_catalogue_version text DEFAULT NULL
) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF p_event_id IS NULL OR p_request_id IS NULL
        OR p_event_id !~ '^[0-9a-f-]{36}$' OR p_request_id !~ '^[0-9a-f-]{36}$'
        OR (p_target_status IN ('submitted', 'approved', 'rejected', 'retired')
            AND (p_reason_code IS NULL OR p_reason_code COLLATE "C" !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'))
        OR (p_target_status = 'draft' AND p_reason_code IS NOT NULL) THEN
        RAISE EXCEPTION 'Invalid skill transition audit references' USING ERRCODE = '23514';
    END IF;
    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, reason_code,
        policy_version, reference, before_reference, after_reference, coi_result, justification_ref, versions
    ) VALUES (
        p_tenant_id, p_event_id, clock_timestamp(),
        CASE
            WHEN p_previous_version IS NULL THEN 'definition.drafted'
            WHEN p_target_status = 'draft' THEN 'definition.draft_updated'
            WHEN p_target_status = 'submitted' THEN 'definition.submitted'
            ELSE 'definition.' || p_target_status
        END,
        p_actor_id::text, p_actor_role,
        CASE WHEN p_kind IN ('instruments', 'attempt-policies') THEN 'R08' ELSE 'R07' END,
        p_skill_id::text,
        CASE
            WHEN p_previous_version IS NULL THEN 'C'
            WHEN p_target_status IN ('approved', 'rejected', 'retired') THEN 'A'
            ELSE 'U'
        END,
        'succeeded', p_reason_code, 'qisha-access-matrix-1.0.0', p_request_id,
        p_skill_id::text || ':' || p_previous_version::text,
        p_skill_id::text || ':' || (coalesce(p_previous_version, 0) + 1)::text,
        CASE WHEN p_target_status IN ('approved','rejected','retired') THEN 'independent' END, p_justification_ref,
        (CASE WHEN p_grant_ref IS NULL THEN ARRAY[]::text[]
            ELSE ARRAY[(CASE WHEN p_review_purpose = 'r07_skill_group_review' THEN 'r07_group_review'
                ELSE p_review_purpose END) || ':' || p_grant_ref::text] END)
        || (CASE WHEN p_catalogue_version IS NULL OR p_catalogue_version = '1.0.0' THEN ARRAY[]::text[]
            ELSE ARRAY['m15.skill_definition_decision:' || p_catalogue_version] END)
    );
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Skill transition audit was not persisted' USING ERRCODE = '23514';
    END IF;
END;
$$;

CREATE FUNCTION app.m04_create_skill(
    p_session_proof text, p_csrf_proof text, p_skill_id uuid, p_program_id uuid,
    p_cohort_id uuid, p_group_id uuid, p_namespace text, p_code text, p_def_version text,
    p_canonical_content text, p_key_digest bytea, p_request_digest bytea,
    p_replay_ttl interval, p_event_id text, p_request_id text,
    p_kind text DEFAULT 'skills', p_supersedes_id uuid DEFAULT NULL
) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE op text := CASE WHEN p_supersedes_id IS NULL THEN 'D-02' ELSE 'D-09' END;
BEGIN
    SELECT * INTO actor FROM defs.require_skill_authority(
        p_session_proof, p_csrf_proof, p_program_id, p_cohort_id, p_group_id, false, NULL, p_kind
    );
    IF p_namespace COLLATE "C" !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$'
        OR p_code COLLATE "C" !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,59}$'
        OR p_def_version COLLATE "C" !~ '^[A-Za-z0-9][A-Za-z0-9_.-]{0,19}$'
        OR p_replay_ttl IS NULL OR NOT isfinite(p_replay_ttl) OR p_replay_ttl <= interval '0 seconds' THEN
        RAISE EXCEPTION 'Invalid skill definition identifiers or receipt expiry' USING ERRCODE = '23514';
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended(actor.tenant_id::text, 4));
    IF p_supersedes_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM defs.skill_version AS parent
        WHERE (parent.tenant_id, parent.id, parent.program_id, parent.kind, parent.namespace, parent.code)
            = (actor.tenant_id, p_supersedes_id, p_program_id, p_kind, p_namespace, p_code)
          AND (parent.cohort_id, parent.group_id) IS NOT DISTINCT FROM (p_cohort_id, p_group_id)
          AND parent.status = 'approved' AND parent.content_canonical = p_canonical_content
          AND (p_kind <> 'instruments' OR parent.drafted_by = actor.user_id)
    ) THEN
        RAISE EXCEPTION 'Approved definition source is required' USING ERRCODE = '42501';
    END IF;

    -- Also serialize direct calls to the command, which do not own the
    -- application's receipt lookup lock.
    PERFORM pg_advisory_xact_lock(hashtextextended(concat_ws(':', 'm04_create_skill',
        actor.tenant_id::text, actor.user_id::text, actor.auth_epoch::text, encode(p_key_digest, 'hex')), 0));
    IF EXISTS (
        SELECT 1 FROM defs.definition_replay AS receipt
        WHERE (receipt.tenant_id, receipt.actor_id, receipt.auth_epoch, receipt.operation, receipt.key_digest)
                = (actor.tenant_id, actor.user_id, actor.auth_epoch, op, p_key_digest)
    ) THEN
        RETURN 'conflict';
    END IF;

    INSERT INTO defs.skill_version (
        tenant_id, id, program_id, cohort_id, group_id, namespace, code, def_version,
        status, content, content_canonical, drafted_by, version, kind, supersedes_id
    ) VALUES (
        actor.tenant_id, p_skill_id, p_program_id, p_cohort_id, p_group_id, p_namespace, p_code, p_def_version,
        'draft', defs.checked_definition_content(p_kind, p_canonical_content), p_canonical_content,
        actor.user_id, 1, p_kind, p_supersedes_id
    ) ON CONFLICT DO NOTHING;
    IF NOT FOUND THEN
        RETURN 'conflict';
    END IF;
    INSERT INTO defs.definition_replay (
        tenant_id, actor_id, auth_epoch, operation, key_digest,
        request_digest, resource_id, expires_at
    ) VALUES (
        actor.tenant_id, actor.user_id, actor.auth_epoch, op, p_key_digest,
        p_request_digest, p_skill_id, clock_timestamp() + p_replay_ttl
    );
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Skill draft receipt was not persisted' USING ERRCODE = '23514';
    END IF;
    PERFORM audit.append_skill_transition(
        actor.tenant_id, actor.user_id, actor.active_role, p_skill_id,
        NULL, 'draft', NULL, NULL, p_event_id, p_request_id, NULL, p_kind
    );
    PERFORM 1 FROM defs.require_skill_authority(
        p_session_proof, p_csrf_proof, p_program_id, p_cohort_id, p_group_id, false, NULL, p_kind
    );
    RETURN 'saved';
END;
$$;

CREATE FUNCTION app.m04_update_skill(
    p_session_proof text, p_csrf_proof text, p_skill_id uuid, p_expected_version integer,
    p_target_status text, p_canonical_content text, p_reason_code text, p_reason_note text,
    p_event_id text, p_request_id text
) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE previous defs.skill_version;
DECLARE new_content jsonb;
DECLARE new_canonical text;
DECLARE approval_hash text;
DECLARE approver uuid;
DECLARE justification_ref uuid;
DECLARE reviewer boolean := p_target_status IN ('approved', 'rejected', 'retired');
DECLARE operation text := CASE p_target_status WHEN 'approved' THEN 'approve'
    WHEN 'rejected' THEN 'reject' WHEN 'retired' THEN 'retire' END;
DECLARE catalogue_version text;
BEGIN
    IF p_target_status IS NULL OR p_target_status NOT IN ('draft', 'submitted', 'approved', 'rejected', 'retired')
        OR (p_target_status = 'draft' AND p_reason_note IS NOT NULL) THEN
        RAISE EXCEPTION 'Invalid skill state' USING ERRCODE = '23514';
    END IF;
    -- Acquire the authority fence before taking a resource row lock.
    PERFORM 1 FROM app.lock_int001_session(p_session_proof);
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Current skill definition authority is required' USING ERRCODE = '42501';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(app.current_tenant()::text, 4));
    SELECT * INTO previous FROM defs.skill_version AS skill
    WHERE (skill.tenant_id, skill.id) = (app.current_tenant(), p_skill_id)
    FOR UPDATE;
    IF NOT FOUND THEN
        RETURN 'conflict';
    END IF;
    SELECT * INTO actor FROM defs.require_skill_authority(
        p_session_proof, p_csrf_proof, previous.program_id, previous.cohort_id,
        previous.group_id, reviewer, previous.drafted_by, previous.kind, operation
    );
    IF reviewer = (actor.user_id = previous.drafted_by) THEN
        RAISE EXCEPTION 'Invalid skill definition actor' USING ERRCODE = '42501';
    END IF;
    IF previous.version IS DISTINCT FROM p_expected_version
        OR previous.status <> (CASE WHEN p_target_status = 'retired' THEN 'approved'
            WHEN reviewer THEN 'submitted' ELSE 'draft' END) THEN
        RETURN 'conflict';
    END IF;

    IF p_target_status <> 'draft' THEN
        SELECT entry.catalogue_version INTO catalogue_version FROM defs.definition_reason_code AS entry
        WHERE (entry.kind, entry.status, entry.code) = (previous.kind, p_target_status, p_reason_code)
          AND entry.active
        FOR SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Approved skill decision reason is required' USING ERRCODE = '23514';
        END IF;
    END IF;

    IF p_target_status IN ('submitted', 'approved') AND previous.kind <> 'skills'
        AND NOT defs.batch2_links_current(previous) THEN
        RETURN 'conflict';
    END IF;

    new_content := previous.content;
    new_canonical := previous.content_canonical;
    IF p_target_status = 'draft' THEN
        new_content := defs.checked_definition_content(previous.kind, p_canonical_content);
        new_canonical := p_canonical_content;
    ELSIF p_target_status = 'approved' THEN
        approval_hash := encode(sha256(convert_to(new_canonical, 'UTF8')), 'hex');
        approver := actor.user_id;
    ELSIF p_target_status = 'retired' THEN
        approval_hash := previous.content_sha256;
        approver := previous.approved_by;
    END IF;

    BEGIN
        UPDATE defs.skill_version AS skill
        SET status = p_target_status, content = new_content, content_canonical = new_canonical,
        content_sha256 = approval_hash, approved_by = approver, version = previous.version + 1
        WHERE (skill.tenant_id, skill.id) = (previous.tenant_id, previous.id);
        IF NOT FOUND THEN RETURN 'conflict'; END IF;
    EXCEPTION WHEN exclusion_violation THEN
        RETURN 'conflict';
    END;
    IF p_reason_note IS NOT NULL THEN
        INSERT INTO defs.definition_justification (tenant_id, skill_id, audit_ref, skill_version, note)
        VALUES (actor.tenant_id, p_skill_id, p_event_id, previous.version + 1, btrim(p_reason_note))
        RETURNING id INTO justification_ref;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Skill justification was not persisted' USING ERRCODE = '23514';
        END IF;
    END IF;
    PERFORM audit.append_skill_transition(
        actor.tenant_id, actor.user_id, actor.active_role, p_skill_id,
        previous.version, p_target_status, p_reason_code, justification_ref, p_event_id, p_request_id, actor.grant_ref, previous.kind,
        defs.review_purpose(previous.kind, operation, previous.group_id), catalogue_version
    );
    IF p_target_status = 'approved' THEN
        INSERT INTO defs.definition_approval (
            tenant_id, artifact_type, artifact_id, content_sha256, drafted_by, approved_by, audit_ref
        ) VALUES (
            actor.tenant_id, previous.kind, p_skill_id, approval_hash, previous.drafted_by, approver, p_event_id
        );
    END IF;
    PERFORM 1 FROM defs.require_skill_authority(
        p_session_proof, p_csrf_proof, previous.program_id, previous.cohort_id,
        previous.group_id, reviewer, previous.drafted_by, previous.kind, operation
    );
    RETURN 'saved';
END;
$$;

REVOKE ALL ON FUNCTION defs.require_skill_authority(text, text, uuid, uuid, uuid, boolean, uuid, text, text),
    defs.review_purpose(text, text, uuid),
    defs.checked_skill_content(text),
    audit.append_skill_transition(uuid, uuid, text, uuid, integer, text, text, uuid, text, text, uuid, text, text, text),
    defs.checked_definition_content(text, text), defs.batch2_links_current(defs.skill_version)
    FROM PUBLIC;
REVOKE ALL ON FUNCTION
    app.m04_create_skill(text, text, uuid, uuid, uuid, uuid, text, text, text, text,
                         bytea, bytea, interval, text, text, text, uuid),
    app.m04_update_skill(text, text, uuid, integer, text, text, text, text, text, text)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    app.m04_create_skill(text, text, uuid, uuid, uuid, uuid, text, text, text, text,
                         bytea, bytea, interval, text, text, text, uuid),
    app.m04_update_skill(text, text, uuid, integer, text, text, text, text, text, text)
    TO qisha_app;

RESET ROLE;
