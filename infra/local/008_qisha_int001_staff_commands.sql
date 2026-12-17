-- M03 staff commands and their M12 audit and replay records, L2 only.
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

CREATE TABLE audit.staff_assignment_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    actor_id uuid NOT NULL,
    actor_role text NOT NULL,
    assignment_id uuid NOT NULL,
    event_type text NOT NULL CHECK (event_type IN ('assignment.granted', 'assignment.grant_replayed', 'assignment.revoked')),
    occurred_at timestamptz NOT NULL,
    assignment_version integer NOT NULL CHECK (assignment_version > 0),
    reason_code text,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, assignment_id) REFERENCES core.staff_assignment (tenant_id, id),
    CHECK ((event_type = 'assignment.revoked') = (reason_code IS NOT NULL))
);

CREATE TABLE int001_private.staff_create_receipt (
    tenant_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    active_role text NOT NULL,
    auth_epoch bigint NOT NULL,
    cohort_id uuid NOT NULL,
    request_key bytea NOT NULL CHECK (octet_length(request_key) = 32),
    request_digest bytea NOT NULL CHECK (octet_length(request_digest) = 32),
    assignment_id uuid NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, actor_id, active_role, auth_epoch, cohort_id, request_key),
    FOREIGN KEY (tenant_id, assignment_id) REFERENCES core.staff_assignment (tenant_id, id)
);
ALTER TABLE audit.staff_assignment_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.staff_assignment_event FORCE ROW LEVEL SECURITY;
CREATE POLICY staff_event_append ON audit.staff_assignment_event FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);
ALTER TABLE int001_private.staff_create_receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE int001_private.staff_create_receipt FORCE ROW LEVEL SECURITY;
CREATE POLICY staff_receipt_owner ON int001_private.staff_create_receipt TO qisha_f05_03_owner
    USING (true) WITH CHECK (true);

CREATE FUNCTION int001_private.project_staff(a core.staff_assignment) RETURNS jsonb
LANGUAGE sql STABLE STRICT SET search_path = pg_catalog SET timezone = 'UTC' AS $$
    SELECT jsonb_build_object('id', a.id, 'user_id', a.user_id, 'cohort_id', a.cohort_id,
        'duty', a.duty, 'valid_from', to_jsonb(lower(a.validity)), 'valid_to', to_jsonb(upper(a.validity)),
        'revoked_at', to_jsonb(a.revoked_at), 'version', a.version)
        || CASE WHEN a.group_id IS NULL THEN '{}' ELSE jsonb_build_object('group_id', a.group_id) END;
$$;

CREATE FUNCTION int001_private.can_manage_staff(actor_tenant uuid, actor_user uuid, actor_role text,
    actor_program uuid, actor_cohort uuid, actor_group uuid, scoped_program uuid,
    scoped_cohort uuid, scoped_group uuid, checked_at timestamptz) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT CASE
        WHEN actor_role = 'OrgAdmin' THEN actor_program IS NULL
        WHEN actor_role = 'TrainingManager' AND scoped_group IS NULL AND actor_group IS NULL THEN
            (actor_program IS NULL OR actor_program = scoped_program)
            AND (actor_cohort IS NULL OR actor_cohort = scoped_cohort)
            AND EXISTS (SELECT 1 FROM core.staff_assignment AS a
                WHERE (a.tenant_id, a.user_id, a.program_id, a.cohort_id)
                    = (actor_tenant, actor_user, scoped_program, scoped_cohort)
                  AND a.group_id IS NULL AND a.duty = 'manager'
                  AND a.revoked_at IS NULL AND a.validity @> checked_at)
        ELSE false END;
$$;

CREATE FUNCTION app.int001_create_staff(session_proof text, csrf_proof text, target_cohort uuid, target_group uuid,
    subject uuid, requested_duty text, starts_at timestamptz, ends_at timestamptz,
    idempotency_key uuid, attempt_id uuid, replay_window interval) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE target_program uuid;
DECLARE checked_at timestamptz;
DECLARE key_digest bytea;
DECLARE payload_digest bytea;
DECLARE receipt int001_private.staff_create_receipt;
DECLARE assignment core.staff_assignment;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN RETURN jsonb_build_object('code', 'csrf_rejected'); END IF;
    checked_at := clock_timestamp();
    SELECT c.program_id INTO target_program FROM core.cohort AS c
        JOIN core.program AS p ON (p.tenant_id, p.id) = (c.tenant_id, c.program_id)
        WHERE (c.tenant_id, c.id) = (actor.tenant_id, target_cohort) AND p.status IN ('active', 'archived');
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'not_found'); END IF;
    SELECT s.program_id,s.cohort_id,s.group_id INTO actor.program_id,actor.cohort_id,actor.group_id
        FROM int001_private.session_scope(actor.tenant_id,actor.session_id,target_program,target_cohort,target_group) AS s;
    IF NOT FOUND THEN RETURN jsonb_build_object('code','forbidden'); END IF;
    IF NOT int001_private.can_manage_staff(actor.tenant_id, actor.user_id, actor.active_role,
        actor.program_id, actor.cohort_id, actor.group_id, target_program, target_cohort, target_group, checked_at) THEN
        RETURN jsonb_build_object('code', 'forbidden');
    END IF;
    IF target_group IS NOT NULL AND NOT EXISTS (SELECT 1 FROM core.cohort_group AS g
        WHERE (g.tenant_id, g.program_id, g.cohort_id, g.id) = (actor.tenant_id, target_program, target_cohort, target_group)) THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;
    IF requested_duty IS NULL OR requested_duty NOT IN ('manager', 'trainer', 'me', 'reviewer', 'assessor')
       OR (target_group IS NOT NULL AND requested_duty NOT IN ('manager', 'trainer', 'me'))
       OR subject IS NULL OR starts_at IS NULL OR NOT isfinite(starts_at)
       OR (ends_at IS NOT NULL AND (NOT isfinite(ends_at) OR ends_at <= starts_at))
       OR replay_window IS NULL OR replay_window <= interval '0 seconds'
       OR idempotency_key IS NULL OR attempt_id IS NULL THEN
        RETURN jsonb_build_object('code', 'validation_failed');
    END IF;
    IF requested_duty = 'reviewer' AND actor.user_id = subject THEN
        RETURN jsonb_build_object('code', 'separation_of_duties');
    END IF;
    key_digest := sha256(uuid_send(idempotency_key));
    payload_digest := sha256(convert_to(jsonb_build_array(target_group, subject, requested_duty,
        extract(epoch FROM starts_at), extract(epoch FROM ends_at))::text, 'UTF8'));
    SELECT * INTO receipt FROM int001_private.staff_create_receipt AS r
        WHERE (r.tenant_id, r.actor_id, r.active_role, r.auth_epoch, r.cohort_id, r.request_key)
         = (actor.tenant_id, actor.user_id, actor.active_role, actor.auth_epoch, target_cohort, key_digest);
    IF FOUND THEN
        IF receipt.expires_at <= checked_at THEN RETURN jsonb_build_object('code', 'state_conflict'); END IF;
        IF receipt.request_digest <> payload_digest THEN RETURN jsonb_build_object('code', 'idempotency_key_reused'); END IF;
        SELECT * INTO STRICT assignment FROM core.staff_assignment AS a
            WHERE (a.tenant_id, a.id) = (actor.tenant_id, receipt.assignment_id);
        INSERT INTO audit.staff_assignment_event VALUES (actor.tenant_id, attempt_id, actor.user_id, actor.active_role,
            assignment.id, 'assignment.grant_replayed', checked_at, assignment.version, NULL);
        RETURN jsonb_build_object('row', int001_private.project_staff(assignment), 'replayed', true);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM gov.role_assignment AS r JOIN core.user_account AS u
        ON (u.tenant_id, u.id) = (r.tenant_id, r.user_id)
        WHERE (r.tenant_id, r.user_id) = (actor.tenant_id, subject) AND u.active
          AND r.revoked_at IS NULL AND r.validity @> checked_at
          AND (r.program_id IS NULL OR r.program_id = target_program)
          AND (r.cohort_id IS NULL OR r.cohort_id = target_cohort)
          AND (r.group_id IS NULL OR r.group_id = target_group)
          AND CASE requested_duty
            WHEN 'manager' THEN r.role = 'TrainingManager'
            WHEN 'trainer' THEN r.role = 'Trainer'
            WHEN 'me' THEN r.role = 'MEOfficer'
            WHEN 'assessor' THEN r.role = 'Trainer'
            ELSE r.role IN ('TrainingManager', 'MEOfficer', 'ExpertApprover') END) THEN
        RETURN jsonb_build_object('code', 'not_found');
    END IF;
    BEGIN
        INSERT INTO core.staff_assignment (tenant_id, id, user_id, program_id, cohort_id, group_id, duty, validity)
            VALUES (actor.tenant_id, gen_random_uuid(), subject, target_program, target_cohort, target_group,
                    requested_duty, tstzrange(starts_at, ends_at)) RETURNING * INTO assignment;
    EXCEPTION WHEN exclusion_violation THEN
        RETURN jsonb_build_object('code', 'state_conflict');
    END;
    INSERT INTO int001_private.staff_create_receipt VALUES (actor.tenant_id, actor.user_id, actor.active_role,
        actor.auth_epoch, target_cohort, key_digest, payload_digest, assignment.id,
        checked_at + replay_window);
    INSERT INTO audit.staff_assignment_event VALUES (actor.tenant_id, attempt_id, actor.user_id, actor.active_role,
        assignment.id, 'assignment.granted', checked_at, assignment.version, NULL);
    RETURN jsonb_build_object('row', int001_private.project_staff(assignment), 'replayed', false);
END;
$$;

CREATE FUNCTION app.int001_revoke_staff(session_proof text, csrf_proof text, assignment_id uuid,
    expected_version integer, reason text, attempt_id uuid, note text DEFAULT NULL) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE assignment core.staff_assignment;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN RETURN jsonb_build_object('code', 'csrf_rejected'); END IF;
    checked_at := clock_timestamp();
    SELECT * INTO assignment FROM core.staff_assignment AS a WHERE (a.tenant_id, a.id) = (actor.tenant_id, assignment_id);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'not_found'); END IF;
    SELECT s.program_id,s.cohort_id,s.group_id INTO actor.program_id,actor.cohort_id,actor.group_id
        FROM int001_private.session_scope(actor.tenant_id,actor.session_id,assignment.program_id,assignment.cohort_id,assignment.group_id) AS s;
    IF NOT FOUND THEN RETURN jsonb_build_object('code','forbidden'); END IF;
    IF NOT int001_private.can_manage_staff(actor.tenant_id, actor.user_id, actor.active_role,
        actor.program_id, actor.cohort_id, actor.group_id, assignment.program_id, assignment.cohort_id,
        assignment.group_id, checked_at) THEN
        RETURN jsonb_build_object('code', 'forbidden');
    END IF;
    IF reason IS DISTINCT FROM 'admin_revoke' OR attempt_id IS NULL
       OR (note IS NOT NULL AND char_length(note) NOT BETWEEN 1 AND 1000) THEN
        RETURN jsonb_build_object('code', 'validation_failed');
    END IF;
    IF expected_version IS NULL THEN RETURN jsonb_build_object('code', 'precondition_required'); END IF;
    IF assignment.version <> expected_version THEN RETURN jsonb_build_object('code', 'precondition_failed'); END IF;
    IF assignment.revoked_at IS NOT NULL THEN RETURN jsonb_build_object('code', 'state_conflict'); END IF;
    UPDATE core.staff_assignment AS a SET revoked_at = checked_at, revocation_reason = reason,
        revocation_note = note, version = a.version + 1
        WHERE (a.tenant_id, a.id) = (actor.tenant_id, assignment_id) RETURNING * INTO assignment;
    INSERT INTO audit.staff_assignment_event VALUES (actor.tenant_id, attempt_id, actor.user_id, actor.active_role,
        assignment.id, 'assignment.revoked', checked_at, assignment.version, reason);
    RETURN jsonb_build_object('row', int001_private.project_staff(assignment), 'replayed', false);
END;
$$;

CREATE FUNCTION app.int001_list_staff(session_proof text, target_cohort uuid, after_id uuid, page_size integer)
RETURNS jsonb LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE target_program uuid;
DECLARE visibility text;
DECLARE rows jsonb;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(session_proof);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'unauthenticated'); END IF;
    IF page_size IS NULL OR page_size NOT BETWEEN 1 AND 201 THEN
        RETURN jsonb_build_object('code', 'validation_failed');
    END IF;
    SELECT c.program_id INTO target_program FROM core.cohort AS c
        JOIN core.program AS p ON (p.tenant_id, p.id) = (c.tenant_id, c.program_id)
        WHERE (c.tenant_id, c.id) = (actor.tenant_id, target_cohort) AND p.status IN ('active', 'archived');
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'not_found'); END IF;
    IF actor.active_role = 'OrgAdmin' AND EXISTS (
        SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,NULL,NULL,NULL)) THEN
        visibility := 'tenant';
    ELSIF actor.active_role = 'TrainingManager' AND EXISTS (
        SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,target_program,target_cohort,NULL))
        AND EXISTS (SELECT 1 FROM core.staff_assignment AS a WHERE
            (a.tenant_id,a.user_id,a.program_id,a.cohort_id,a.duty) =
            (actor.tenant_id,actor.user_id,target_program,target_cohort,'manager')
            AND a.group_id IS NULL AND a.revoked_at IS NULL AND a.validity @> clock_timestamp()) THEN
        visibility := 'cohort';
    ELSIF actor.active_role IN ('Trainer','MEOfficer','ExpertApprover') AND EXISTS (
        SELECT 1 FROM core.staff_assignment AS a WHERE
            (a.tenant_id,a.user_id,a.cohort_id)=(actor.tenant_id,actor.user_id,target_cohort)
            AND EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,
                a.program_id,a.cohort_id,a.group_id))) THEN visibility := 'own';
    ELSE RETURN jsonb_build_object('code','not_found'); END IF;
    SELECT coalesce(jsonb_agg(int001_private.project_staff(a) ORDER BY a.id), '[]') INTO rows
    FROM (SELECT a.* FROM core.staff_assignment AS a
          WHERE (a.tenant_id, a.cohort_id) = (actor.tenant_id, target_cohort)
            AND (after_id IS NULL OR a.id > after_id)
            AND CASE visibility WHEN 'tenant' THEN true WHEN 'cohort' THEN a.group_id IS NULL
                ELSE a.user_id = actor.user_id AND EXISTS (SELECT 1 FROM int001_private.session_scope(
                actor.tenant_id,actor.session_id,a.program_id,a.cohort_id,a.group_id)) END
          ORDER BY a.id LIMIT page_size) AS selected
    JOIN core.staff_assignment AS a ON (a.tenant_id, a.id) = (selected.tenant_id, selected.id);
    RETURN jsonb_build_object('rows', rows);
END;
$$;

REVOKE ALL ON FUNCTION app.int001_create_staff(text, text, uuid, uuid, uuid, text, timestamptz, timestamptz,
    uuid, uuid, interval), app.int001_revoke_staff(text, text, uuid, integer, text, uuid, text),
    app.int001_list_staff(text, uuid, uuid, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_create_staff(text, text, uuid, uuid, uuid, text, timestamptz, timestamptz,
    uuid, uuid, interval), app.int001_revoke_staff(text, text, uuid, integer, text, uuid, text),
    app.int001_list_staff(text, uuid, uuid, integer) TO qisha_app;
RESET ROLE;
