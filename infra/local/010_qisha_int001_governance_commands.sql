-- M02's role and grant lifecycle in the disposable authority profile.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use the disposable F05-03 loopback database';
    END IF;
END;
$$;
SET ROLE qisha_f05_03_owner;

ALTER TABLE gov.scoped_grant ADD COLUMN grantee_role text CHECK (grantee_role IN
    ('OrgAdmin', 'TrainingManager', 'Trainer', 'MEOfficer', 'Trainee', 'ExpertApprover'));

CREATE FUNCTION int001_private.definition_review_purpose(purpose text) RETURNS boolean
LANGUAGE sql IMMUTABLE STRICT SET search_path = pg_catalog AS $$
    SELECT purpose COLLATE "C" ~ '^m04:(skills:(reject|retire)|(skill-maps|targets):(detail|approve|reject|retire)|attempt-policies:approve)$';
$$;
REVOKE ALL ON FUNCTION int001_private.definition_review_purpose(text) FROM PUBLIC;

-- Installed independent institutional delegations. A role, staff duty or
-- ordinary grant cannot provision one. There is no application DML grant.
CREATE TABLE gov.independent_delegation (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    expert_id uuid NOT NULL,
    delegated_by uuid NOT NULL,
    scope_ref uuid,
    auth_epoch bigint NOT NULL CHECK (auth_epoch > 0),
    validity tstzrange NOT NULL CHECK (NOT isempty(validity) AND NOT lower_inf(validity) AND NOT upper_inf(validity)),
    revoked_at timestamptz,
    approval_ref uuid NOT NULL,
    may_approve boolean NOT NULL,
    may_revoke boolean NOT NULL,
    may_decide_account boolean NOT NULL DEFAULT false,
    program_id uuid,
    cohort_id uuid,
    group_id uuid,
    covers_descendants boolean NOT NULL DEFAULT false,
    institutional_evidence bytea CHECK(octet_length(institutional_evidence)=32),
    purpose text NOT NULL DEFAULT 'r02_authority_review'
        CHECK (purpose IN ('r02_authority_review', 'r07_skill_group_review')
            OR int001_private.definition_review_purpose(purpose)),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, expert_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, delegated_by) REFERENCES core.user_account (tenant_id, id),
    CHECK (expert_id <> delegated_by),
    CHECK (may_approve OR may_revoke OR may_decide_account),
    CHECK (purpose = 'r02_authority_review' OR (
        program_id IS NOT NULL AND cohort_id IS NOT NULL
        AND (group_id IS NOT NULL OR purpose = 'm04:attempt-policies:approve')
        AND scope_ref IS NOT DISTINCT FROM coalesce(group_id,cohort_id) AND NOT covers_descendants
        AND institutional_evidence IS NOT NULL AND may_approve AND NOT may_revoke AND NOT may_decide_account
    ))
);

-- Request state is decision history. Active and revoked evidence exists
-- only in gov.role_assignment and gov.scoped_grant, respectively.
CREATE TABLE gov.authority_request (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    kind text NOT NULL CHECK (kind IN ('role', 'grant')),
    subject_id uuid NOT NULL,
    requester_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('OrgAdmin','TrainingManager','Trainer','MEOfficer','Trainee','ExpertApprover')),
    grant_type text,
    program_id uuid NOT NULL,
    cohort_id uuid,
    group_id uuid,
    validity tstzrange NOT NULL CHECK (NOT isempty(validity) AND NOT lower_inf(validity) AND lower_inc(validity) AND NOT upper_inc(validity)),
    replay_digest bytea NOT NULL CHECK (octet_length(replay_digest) = 32),
    payload_digest bytea NOT NULL CHECK (octet_length(payload_digest) = 32),
    decision text CHECK (decision IN ('approved', 'rejected')),
    request_ref uuid NOT NULL,
    request_note text CHECK (char_length(request_note) BETWEEN 1 AND 1000),
    decision_note text CHECK (char_length(decision_note) BETWEEN 1 AND 1000),
    revocation_note text CHECK (char_length(revocation_note) BETWEEN 1 AND 1000),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, requester_id, kind, replay_digest),
    FOREIGN KEY (tenant_id, subject_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, requester_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id) REFERENCES core.cohort (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id) REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id),
    CHECK (group_id IS NULL OR cohort_id IS NOT NULL),
    CHECK ((kind = 'grant') = (grant_type IS NOT NULL))
);

CREATE TABLE audit.governance_authority_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    authority_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL,
    event_type text NOT NULL CHECK (event_type IN ('role.requested','role.granted','role.rejected','role.revoked','role.replayed',
        'grant.requested','grant.approved','grant.rejected','grant.revoked','grant.replayed','escalation.raised')),
    reason_code text CHECK (reason_code ~ '^[A-Za-z0-9_.-]{1,80}$'),
    evidence_ref uuid,
    version integer NOT NULL CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, authority_id) REFERENCES gov.authority_request (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id)
);

ALTER TABLE audit.governance_authority_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.governance_authority_event FORCE ROW LEVEL SECURITY;
CREATE POLICY governance_event_read ON audit.governance_authority_event FOR SELECT TO qisha_f05_03_owner USING (true);
CREATE POLICY governance_event_append ON audit.governance_authority_event FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);
DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY['gov.independent_delegation', 'gov.authority_request']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY governance_owner ON %s TO qisha_f05_03_owner USING (true) WITH CHECK (true)', relation);
        EXECUTE format('CREATE TRIGGER authority_fence BEFORE INSERT OR UPDATE OR DELETE ON %s '
            'FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write()', relation);
    END LOOP;
END;
$$;

CREATE FUNCTION int001_private.grant_capability(kind text)
RETURNS TABLE (roles text[], resource text, purpose text)
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$
    SELECT c.roles, c.resource, c.purpose FROM (VALUES
        ('teaching_minimal', ARRAY['Trainer'], 'R12', 'TEACHING_SUPPORT'),
        ('individual_quality', ARRAY['MEOfficer'], 'R12', 'QUALITY_ASSURANCE'),
        ('approval_review', ARRAY['ExpertApprover'], 'R12', 'REVIEW_DECISION'),
        ('tm_individual_exception', ARRAY['TrainingManager'], 'R12', 'PROGRAM_MANAGEMENT'),
        ('delegated_review', ARRAY['TrainingManager', 'MEOfficer'], 'R17', 'REVIEW_DECISION'),
        ('aggregate_export', ARRAY['MEOfficer'], 'R23', 'AGGREGATE_EXPORT')
    ) AS c(kind, roles, resource, purpose) WHERE c.kind = $1;
$$;

CREATE FUNCTION int001_private.scoped_review_authority(request gov.authority_request, checked_at timestamptz, for_revoke boolean)
RETURNS TABLE (expert_id uuid, delegated_by uuid) LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT DISTINCT d.expert_id, d.delegated_by FROM gov.independent_delegation AS d
    JOIN core.user_account AS u ON (u.tenant_id, u.id, u.auth_epoch) = (d.tenant_id, d.expert_id, d.auth_epoch)
    JOIN gov.role_assignment AS r ON (r.tenant_id, r.user_id) = (d.tenant_id, d.expert_id)
    JOIN core.staff_assignment AS a ON (a.tenant_id, a.user_id) = (d.tenant_id, d.expert_id)
    WHERE d.tenant_id = request.tenant_id AND d.purpose = 'r02_authority_review'
      AND u.active AND request.cohort_id IS NOT NULL
      AND (d.program_id,d.cohort_id)=(request.program_id,request.cohort_id)
      AND CASE WHEN request.group_id IS NULL THEN d.group_id IS NULL
               ELSE d.group_id = request.group_id OR (d.group_id IS NULL AND d.covers_descendants
                                                      AND d.institutional_evidence IS NOT NULL) END
      AND d.revoked_at IS NULL AND d.validity @> checked_at
      AND CASE WHEN for_revoke THEN d.may_revoke ELSE d.may_approve END
      AND r.role = 'ExpertApprover' AND r.revoked_at IS NULL AND r.validity @> checked_at
      AND (r.program_id IS NULL OR r.program_id = request.program_id)
      AND (r.cohort_id IS NULL OR r.cohort_id = request.cohort_id)
      AND (r.group_id IS NULL OR r.group_id = request.group_id)
      AND a.duty = 'reviewer' AND a.revoked_at IS NULL AND a.validity @> checked_at
      AND (a.program_id, a.cohort_id) = (request.program_id, request.cohort_id)
      AND a.group_id IS NULL;
$$;

-- Decisions and pending-state calculations require independence from the
-- request parties. BL-023 grant reads only require current scoped authority.
CREATE FUNCTION int001_private.reviewers(request gov.authority_request, checked_at timestamptz, for_revoke boolean)
RETURNS SETOF uuid LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT DISTINCT a.expert_id
    FROM int001_private.scoped_review_authority(request, checked_at, for_revoke) AS a
    WHERE a.expert_id NOT IN (request.subject_id, request.requester_id)
      AND a.delegated_by NOT IN (request.subject_id, request.requester_id);
$$;

CREATE FUNCTION int001_private.authority_view(request gov.authority_request, checked_at timestamptz) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path = pg_catalog SET timezone = 'UTC' AS $$
DECLARE state text;
DECLARE approver uuid;
DECLARE approval uuid;
DECLARE withdrawal timestamptz;
BEGIN
    IF request.decision = 'approved' THEN
        IF request.kind = 'role' THEN
            SELECT approved_by, audit_ref, revoked_at INTO STRICT approver, approval, withdrawal
            FROM gov.role_assignment WHERE (tenant_id, id) = (request.tenant_id, request.id);
        ELSE
            SELECT approved_by, audit_ref, revoked_at INTO STRICT approver, approval, withdrawal
            FROM gov.scoped_grant WHERE (tenant_id, id) = (request.tenant_id, request.id);
        END IF;
        state := CASE WHEN withdrawal IS NOT NULL THEN 'revoked' WHEN upper(request.validity) <= checked_at THEN 'expired' ELSE 'active' END;
    ELSIF request.decision = 'rejected' THEN state := 'rejected';
    ELSIF upper(request.validity) <= checked_at THEN state := 'expired';
    ELSIF EXISTS (SELECT 1 FROM int001_private.reviewers(request, checked_at, false)) THEN state := 'awaiting_decision';
    ELSE state := 'pending_approver';
    END IF;
    RETURN jsonb_build_object('id', request.id, 'subject_id', request.subject_id, 'role', request.role,
        'requester_id', request.requester_id, 'grant_type', request.grant_type,
        'scope', jsonb_build_array(request.program_id, request.cohort_id, request.group_id), 'state', state,
        'approved_by', approver, 'approval_ref', approval, 'starts_at', lower(request.validity),
        'ends_at', upper(request.validity), 'version', request.version);
END;
$$;

CREATE FUNCTION int001_private.subject_role_current(request gov.authority_request, checked_at timestamptz) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM core.user_account AS u WHERE (u.tenant_id, u.id) = (request.tenant_id, request.subject_id) AND u.active)
       AND (request.kind = 'role' OR EXISTS (SELECT 1 FROM gov.role_assignment AS r
            WHERE (r.tenant_id, r.user_id, r.role) = (request.tenant_id, request.subject_id, request.role)
              AND r.revoked_at IS NULL AND r.validity @> checked_at
              AND (r.program_id IS NULL OR r.program_id = request.program_id)
              AND (r.cohort_id IS NULL OR r.cohort_id = request.cohort_id)
              AND (r.group_id IS NULL OR r.group_id = request.group_id)));
$$;

CREATE FUNCTION app.int001_authority_request(proof text, csrf text, kind text, subject uuid, requested_role text,
    grant_type text, program uuid, cohort uuid, group_scope uuid, begins timestamptz, ends timestamptz,
    idempotency_key uuid, reason text, note text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE capability record;
DECLARE request gov.authority_request;
DECLARE checked_at timestamptz;
DECLARE query_digest bytea;
DECLARE result jsonb;
DECLARE event_id uuid := gen_random_uuid();
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN RETURN jsonb_build_object('code', 'csrf_rejected'); END IF;
    SELECT s.program_id,s.cohort_id,s.group_id INTO actor.program_id,actor.cohort_id,actor.group_id
        FROM int001_private.session_scope(actor.tenant_id,actor.session_id,NULL,NULL,NULL) AS s;
    IF NOT FOUND THEN RETURN jsonb_build_object('code','forbidden'); END IF;
    IF actor.active_role <> 'OrgAdmin' OR actor.program_id IS NOT NULL THEN RETURN jsonb_build_object('code', 'forbidden'); END IF;
    checked_at := clock_timestamp();
    IF kind IS NULL OR kind NOT IN ('role', 'grant') OR subject IS NULL OR program IS NULL
       OR (group_scope IS NOT NULL AND cohort IS NULL) OR idempotency_key IS NULL
       OR reason IS NULL OR reason !~ '^[A-Za-z0-9_.-]{1,80}$'
       OR (note IS NOT NULL AND char_length(note) NOT BETWEEN 1 AND 1000)
       OR (begins IS NOT NULL AND NOT isfinite(begins))
       OR (ends IS NOT NULL AND (NOT isfinite(ends) OR ends <= begins)) THEN
        RETURN jsonb_build_object('code', 'validation_failed');
    END IF;
    IF kind = 'grant' THEN
        SELECT * INTO capability FROM int001_private.grant_capability(grant_type);
        IF NOT FOUND OR begins IS NULL OR ends IS NULL THEN RETURN jsonb_build_object('code', 'validation_failed'); END IF;
        IF subject = actor.user_id THEN RETURN jsonb_build_object('code', 'forbidden'); END IF;
    ELSIF grant_type IS NOT NULL OR requested_role IS NULL OR requested_role NOT IN
        ('OrgAdmin','TrainingManager','Trainer','MEOfficer','Trainee','ExpertApprover')
        OR (ends IS NULL AND requested_role IN ('OrgAdmin','TrainingManager','MEOfficer','ExpertApprover')) THEN
        RETURN jsonb_build_object('code', 'validation_failed');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM core.program AS p WHERE (p.tenant_id, p.id) = (actor.tenant_id, program))
       OR (cohort IS NOT NULL AND NOT EXISTS (SELECT 1 FROM core.cohort AS c
           WHERE (c.tenant_id, c.program_id, c.id) = (actor.tenant_id, program, cohort)))
       OR (group_scope IS NOT NULL AND NOT EXISTS (SELECT 1 FROM core.cohort_group AS g
           WHERE (g.tenant_id, g.program_id, g.cohort_id, g.id) = (actor.tenant_id, program, cohort, group_scope))) THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;
    request.tenant_id := actor.tenant_id;
    request.id := gen_random_uuid();
    request.kind := kind;
    request.subject_id := subject;
    request.requester_id := actor.user_id;
    request.role := requested_role;
    request.grant_type := grant_type;
    request.program_id := program;
    request.cohort_id := cohort;
    request.group_id := group_scope;
    request.request_note := note;
    request.version := 1;
    request.request_ref := event_id;
    request.replay_digest := sha256(uuid_send(idempotency_key));
    IF NOT EXISTS (SELECT 1 FROM core.user_account AS u WHERE (u.tenant_id, u.id) = (actor.tenant_id, subject) AND u.active) THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;
    IF kind = 'grant' THEN
        SELECT r.role INTO request.role FROM gov.role_assignment AS r
        WHERE (r.tenant_id, r.user_id) = (actor.tenant_id, subject)
          AND r.role = ANY(capability.roles) AND r.revoked_at IS NULL AND r.validity @> checked_at
          AND (r.program_id IS NULL OR r.program_id = program) AND (r.cohort_id IS NULL OR r.cohort_id = cohort)
          AND (r.group_id IS NULL OR r.group_id = group_scope) ORDER BY r.role LIMIT 1;
        IF NOT FOUND THEN RETURN jsonb_build_object('code', 'forbidden'); END IF;
    END IF;
    query_digest := sha256(convert_to(jsonb_build_array(kind, subject, request.role, grant_type, program, cohort,
        group_scope, extract(epoch FROM begins), extract(epoch FROM ends), reason, note)::text, 'UTF8'));
    request.payload_digest := query_digest;
    SELECT int001_private.authority_view(r, checked_at) INTO result FROM gov.authority_request AS r
        WHERE (r.tenant_id, r.requester_id, r.kind, r.replay_digest)
          = (actor.tenant_id, actor.user_id, request.kind, request.replay_digest) AND r.payload_digest = query_digest;
    IF FOUND THEN
        IF ends <= checked_at THEN RETURN jsonb_build_object('code', 'state_conflict'); END IF;
        INSERT INTO audit.governance_authority_event VALUES (actor.tenant_id, event_id, (result->>'id')::uuid,
            actor.user_id, checked_at, kind || '.replayed', NULL, NULL, (result->>'version')::integer);
        RETURN result || jsonb_build_object('replayed', true);
    END IF;
    IF EXISTS (SELECT 1 FROM gov.authority_request AS r WHERE (r.tenant_id, r.requester_id, r.kind, r.replay_digest)
          = (actor.tenant_id, actor.user_id, request.kind, request.replay_digest)) THEN
        RETURN jsonb_build_object('code', 'idempotency_key_reused');
    END IF;
    IF ends <= checked_at THEN RETURN jsonb_build_object('code', 'validation_failed'); END IF;
    request.validity := tstzrange(coalesce(begins, checked_at), ends);
    INSERT INTO gov.authority_request SELECT request.*;
    INSERT INTO audit.governance_authority_event VALUES (actor.tenant_id, event_id, request.id,
        actor.user_id, checked_at, kind || '.requested', reason, NULL, 1);
    result := int001_private.authority_view(request, checked_at);
    IF result->>'state' = 'pending_approver' THEN
        INSERT INTO audit.governance_authority_event VALUES (actor.tenant_id, gen_random_uuid(), request.id,
            actor.user_id, checked_at, 'escalation.raised', 'pending_approver', event_id, 1);
    END IF;
    RETURN result;
END;
$$;

CREATE FUNCTION app.int001_authority_decide(proof text, csrf text, kind text, target uuid,
    operation text, expected_tag text, reason text, note text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE request gov.authority_request;
DECLARE result jsonb;
DECLARE state text;
DECLARE capability record;
DECLARE checked_at timestamptz;
DECLARE event_type text;
DECLARE previous_ref uuid;
DECLARE event_id uuid := gen_random_uuid();
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN RETURN jsonb_build_object('code', 'csrf_rejected'); END IF;
    SELECT * INTO request FROM gov.authority_request AS r WHERE (r.tenant_id, r.id, r.kind) = (actor.tenant_id, target, $3);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'not_found'); END IF;
    checked_at := clock_timestamp();
    IF actor.active_role <> 'ExpertApprover' THEN
        RETURN jsonb_build_object('code', CASE WHEN actor.active_role = 'OrgAdmin' AND actor.program_id IS NULL THEN 'forbidden' ELSE 'not_found' END);
    END IF;
    IF actor.user_id IN (request.requester_id, request.subject_id) THEN RETURN jsonb_build_object('code', 'separation_of_duties'); END IF;
    SELECT s.program_id,s.cohort_id,s.group_id INTO actor.program_id,actor.cohort_id,actor.group_id
        FROM int001_private.session_scope(actor.tenant_id,actor.session_id,request.program_id,request.cohort_id,request.group_id) AS s;
    IF NOT FOUND THEN RETURN jsonb_build_object('code','not_found'); END IF;
    IF (actor.program_id IS NOT NULL AND actor.program_id <> request.program_id)
       OR (actor.cohort_id IS NOT NULL AND actor.cohort_id IS DISTINCT FROM request.cohort_id)
       OR (actor.group_id IS NOT NULL AND actor.group_id IS DISTINCT FROM request.group_id)
       OR NOT EXISTS (SELECT 1 FROM int001_private.reviewers(request, checked_at, operation = 'revoke') AS e(id)
                      WHERE e.id = actor.user_id) THEN RETURN jsonb_build_object('code', 'not_found'); END IF;
    IF NOT actor.fresh_step_up THEN RETURN jsonb_build_object('code', 'reauth_required'); END IF;
    result := int001_private.authority_view(request, checked_at);
    state := result->>'state';
    IF expected_tag IS NULL THEN RETURN jsonb_build_object('code', 'precondition_required'); END IF;
    IF expected_tag IS DISTINCT FROM format('"%s:%s:%s"', request.id, request.version, state) THEN
        RETURN jsonb_build_object('code', 'precondition_failed');
    END IF;
    IF operation IS NULL OR operation NOT IN ('approve', 'reject', 'revoke') OR reason IS NULL
       OR reason !~ '^[A-Za-z0-9_.-]{1,80}$' OR (note IS NOT NULL AND char_length(note) NOT BETWEEN 1 AND 1000) THEN
        RETURN jsonb_build_object('code', 'validation_failed'); END IF;
    IF operation = 'revoke' THEN
        IF state <> 'active' THEN RETURN jsonb_build_object('code', 'state_conflict'); END IF;
        previous_ref := (result->>'approval_ref')::uuid;
        IF NOT EXISTS (SELECT 1 FROM audit.governance_authority_event AS e
            WHERE (e.tenant_id, e.authority_id, e.id, e.actor_id, e.event_type)
              = (request.tenant_id, request.id, previous_ref, (result->>'approved_by')::uuid,
                 CASE WHEN kind = 'role' THEN 'role.granted' ELSE 'grant.approved' END)) THEN
            RETURN jsonb_build_object('code', 'forbidden');
        END IF;
        IF kind = 'role' THEN
            UPDATE gov.role_assignment SET revoked_at = checked_at WHERE (tenant_id, id) = (request.tenant_id, request.id);
            UPDATE core.session AS s SET revoked_at = checked_at
            WHERE s.tenant_id = request.tenant_id AND s.user_id = request.subject_id AND s.revoked_at IS NULL
              AND EXISTS (SELECT 1 FROM core.session_role_binding AS b WHERE (b.tenant_id,b.session_id,b.role_assignment_id)
                  = (s.tenant_id,s.id,request.id))
              AND NOT EXISTS (SELECT 1 FROM core.session_role_binding AS b JOIN gov.role_assignment AS r
                  ON (r.tenant_id,r.id,r.user_id) = (b.tenant_id,b.role_assignment_id,b.user_id)
                  WHERE (b.tenant_id,b.session_id) = (s.tenant_id,s.id)
                    AND r.revoked_at IS NULL AND r.validity @> checked_at);
        ELSE
            UPDATE gov.scoped_grant SET revoked_at = checked_at WHERE (tenant_id, id) = (request.tenant_id, request.id);
        END IF;
        event_type := kind || '.revoked';
        request.revocation_note := note;
    ELSE
        IF state <> 'awaiting_decision' OR (operation = 'approve' AND
            (NOT request.validity @> checked_at OR NOT int001_private.subject_role_current(request, checked_at))) THEN
            RETURN jsonb_build_object('code', 'state_conflict');
        END IF;
        previous_ref := request.request_ref;
        IF NOT EXISTS (SELECT 1 FROM audit.governance_authority_event AS e
            WHERE (e.tenant_id, e.authority_id, e.id, e.actor_id, e.event_type)
                = (request.tenant_id, request.id, previous_ref, request.requester_id, kind || '.requested')) THEN
            RETURN jsonb_build_object('code', 'forbidden');
        END IF;
        request.decision := CASE WHEN operation = 'approve' THEN 'approved' ELSE 'rejected' END;
        request.decision_note := note;
        IF operation = 'reject' THEN event_type := kind || '.rejected';
        ELSIF kind = 'role' THEN
            INSERT INTO gov.role_assignment (tenant_id, id, user_id, role, program_id, cohort_id, group_id,
                validity, requested_by, approved_by, audit_ref) VALUES (request.tenant_id, request.id,
                request.subject_id, request.role, request.program_id, request.cohort_id, request.group_id,
                request.validity, request.requester_id, actor.user_id, event_id);
            event_type := 'role.granted';
        ELSE
            SELECT * INTO STRICT capability FROM int001_private.grant_capability(request.grant_type);
            INSERT INTO gov.scoped_grant (tenant_id, id, subject_user_id, grant_type, program_id, cohort_id,
                group_id, resource, purpose_code, validity, requested_by, approved_by, reason_ref, audit_ref, grantee_role)
                VALUES (request.tenant_id, request.id, request.subject_id, request.grant_type, request.program_id,
                request.cohort_id, request.group_id, capability.resource, capability.purpose, request.validity,
                request.requester_id, actor.user_id, request.request_ref, event_id, request.role);
            event_type := 'grant.approved';
        END IF;
    END IF;
    request.version := request.version + 1;
    UPDATE gov.authority_request SET decision = request.decision, version = request.version,
        decision_note = request.decision_note, revocation_note = request.revocation_note
        WHERE (tenant_id, id) = (request.tenant_id, request.id);
    INSERT INTO audit.governance_authority_event VALUES (request.tenant_id, event_id, request.id,
        actor.user_id, checked_at, event_type, reason, previous_ref, request.version);
    RETURN int001_private.authority_view(request, checked_at);
END;
$$;

CREATE FUNCTION app.int001_authority_list(proof text, object_kind text, target uuid)
RETURNS SETOF jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN RETURN; END IF;
    checked_at := clock_timestamp();
    RETURN QUERY SELECT int001_private.authority_view(r, checked_at)
        FROM gov.authority_request AS r WHERE (r.tenant_id, r.kind) = (actor.tenant_id, object_kind)
          AND (target IS NULL OR target = r.id)
          AND ((actor.active_role = 'OrgAdmin' AND EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,NULL,NULL,NULL)))
               OR (EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,r.program_id,r.cohort_id,r.group_id))
                   AND ((actor.user_id = r.subject_id AND (r.kind = 'role' OR actor.active_role = r.role))
                        OR (actor.active_role = 'ExpertApprover' AND actor.fresh_step_up
                            AND CASE WHEN r.kind = 'grant' THEN EXISTS (
                                SELECT 1 FROM int001_private.scoped_review_authority(r, checked_at, false) AS e
                                WHERE e.expert_id = actor.user_id)
                            ELSE EXISTS (SELECT 1 FROM int001_private.reviewers(r, checked_at, false) AS e(id)
                                         WHERE e.id = actor.user_id) END))))
        ORDER BY r.id;
END;
$$;

-- Only effective, attributable grants for the current session are returned.
-- The M02 PDP still checks the grant capability for the action and resource.
CREATE FUNCTION app.int001_current_grant(proof text, grant_id uuid)
RETURNS TABLE (id uuid, tenant_id uuid, grant_type text, grantee_user_id uuid, grantee_role text,
               requested_by uuid, approved_by uuid, program_id uuid, cohort_id uuid, group_id uuid,
               purpose_code text, evidence_ref uuid, valid_from timestamptz, valid_to timestamptz, audit_ref uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN RETURN; END IF;
    checked_at := clock_timestamp();
    RETURN QUERY SELECT g.id, g.tenant_id, g.grant_type, g.subject_user_id, g.grantee_role, g.requested_by,
        g.approved_by, g.program_id, g.cohort_id, g.group_id, g.purpose_code, g.reason_ref,
        lower(g.validity), upper(g.validity), g.audit_ref
        FROM gov.scoped_grant AS g JOIN audit.governance_authority_event AS e
            ON (e.tenant_id, e.authority_id, e.id, e.actor_id, e.event_type)
                 = (g.tenant_id, g.id, g.audit_ref, g.approved_by, 'grant.approved')
        WHERE (g.tenant_id, g.subject_user_id, g.grantee_role) = (actor.tenant_id, actor.user_id, actor.active_role)
          AND (grant_id IS NULL OR g.id = grant_id)
          AND g.revoked_at IS NULL AND g.validity @> checked_at;
END;
$$;

CREATE TABLE audit.teach_result_view (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    actor_id uuid NOT NULL,
    grant_id uuid NOT NULL,
    run_id uuid NOT NULL,
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, grant_id) REFERENCES gov.scoped_grant (tenant_id, id)
);
ALTER TABLE audit.teach_result_view ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.teach_result_view FORCE ROW LEVEL SECURITY;
CREATE POLICY teach_view_append ON audit.teach_result_view FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);

CREATE TABLE audit.int001_authority_denial (
    tenant_id uuid NOT NULL REFERENCES core.tenant (id),
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    actor_id uuid,
    operation text NOT NULL CHECK (operation IN ('role_or_grant','account_state','teach_results')),
    reason_code text NOT NULL CHECK (reason_code ~ '^[a-z][a-z0-9_]{0,79}$'),
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id)
);
ALTER TABLE audit.int001_authority_denial ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.int001_authority_denial FORCE ROW LEVEL SECURITY;
CREATE POLICY int001_denial_append ON audit.int001_authority_denial FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);

CREATE FUNCTION app.int001_record_authority_denial(proof text, operation text, reason text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
DECLARE subject uuid;
BEGIN
    IF tenant IS NULL THEN RETURN false; END IF;
    SELECT a.user_id INTO subject FROM app.lock_int001_session(proof) AS a;
    IF app.current_tenant() IS DISTINCT FROM tenant THEN RETURN false; END IF;
    INSERT INTO audit.int001_authority_denial (tenant_id,actor_id,operation,reason_code,occurred_at)
        VALUES (tenant,subject,operation,reason,clock_timestamp());
    RETURN true;
END;
$$;

CREATE FUNCTION app.int001_audit_teach_view(proof text, grant_ref uuid, run_ref uuid, program uuid, cohort uuid, group_scope uuid)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND OR actor.active_role <> 'Trainer' OR run_ref IS NULL OR grant_ref IS NULL
       OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,program,cohort,group_scope)) THEN RETURN false; END IF;
    checked_at := clock_timestamp();
    IF NOT EXISTS (SELECT 1 FROM app.int001_current_grant(proof, grant_ref) AS g
        WHERE g.grant_type = 'teaching_minimal' AND g.purpose_code = 'TEACHING_SUPPORT' AND g.program_id = program
          AND (g.cohort_id IS NULL OR g.cohort_id = cohort) AND (g.group_id IS NULL OR g.group_id = group_scope))
       OR NOT EXISTS (SELECT 1 FROM core.staff_assignment AS a
           WHERE (a.tenant_id,a.user_id,a.program_id,a.cohort_id) = (actor.tenant_id,actor.user_id,program,cohort)
             AND a.group_id IS NOT DISTINCT FROM group_scope AND a.duty = 'trainer' AND a.revoked_at IS NULL
             AND a.validity @> checked_at) THEN RETURN false; END IF;
    INSERT INTO audit.teach_result_view (tenant_id,actor_id,grant_id,run_id,occurred_at)
        VALUES (actor.tenant_id,actor.user_id,grant_ref,run_ref,checked_at);
    RETURN true;
END;
$$;

REVOKE ALL ON FUNCTION app.int001_authority_request(text,text,text,uuid,text,text,uuid,uuid,uuid,timestamptz,timestamptz,uuid,text,text),
    app.int001_authority_decide(text,text,text,uuid,text,text,text,text), app.int001_authority_list(text,text,uuid),
    app.int001_current_grant(text,uuid), app.int001_audit_teach_view(text,uuid,uuid,uuid,uuid,uuid),
    app.int001_record_authority_denial(text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_authority_request(text,text,text,uuid,text,text,uuid,uuid,uuid,timestamptz,timestamptz,uuid,text,text),
    app.int001_authority_decide(text,text,text,uuid,text,text,text,text), app.int001_authority_list(text,text,uuid),
    app.int001_current_grant(text,uuid), app.int001_audit_teach_view(text,uuid,uuid,uuid,uuid,uuid),
    app.int001_record_authority_denial(text,text,text) TO qisha_app;
RESET ROLE;
