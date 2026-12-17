-- M01 session and account commands for the disposable INT-001 profile.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use the disposable F05-03 loopback database';
    END IF;
END;
$$;

-- Only M01's verified credential and security-state services receive this
-- login. The ordinary application login cannot assert an identity or factor.
CREATE ROLE qisha_int001_m01 LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
GRANT CONNECT ON DATABASE qisha_f05_03_test TO qisha_int001_m01;
SET ROLE qisha_f05_03_owner;
GRANT USAGE ON SCHEMA app TO qisha_int001_m01;
GRANT EXECUTE ON FUNCTION app.bind_session(text) TO qisha_int001_m01;

ALTER TABLE core.session
    ADD COLUMN mfa_pending boolean NOT NULL DEFAULT false,
    ADD COLUMN step_up_factor_verified boolean NOT NULL DEFAULT false,
    ADD COLUMN idle_window interval CHECK (idle_window > interval '0'),
    ADD CONSTRAINT session_factor_requires_step_up CHECK (NOT step_up_factor_verified OR step_up_expires_at IS NOT NULL);
ALTER TABLE core.user_account ADD COLUMN account_version bigint NOT NULL DEFAULT 1 CHECK (account_version > 0);


-- Capture attributable bindings at issuance. New grants require rotation.
CREATE TABLE core.session_role_binding (
    tenant_id uuid NOT NULL,
    session_id uuid NOT NULL,
    user_id uuid NOT NULL,
    role_assignment_id uuid NOT NULL,
    PRIMARY KEY (tenant_id, session_id, role_assignment_id),
    FOREIGN KEY (tenant_id, session_id) REFERENCES core.session (tenant_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, role_assignment_id, user_id) REFERENCES gov.role_assignment (tenant_id, id, user_id)
);
ALTER TABLE core.session_role_binding ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.session_role_binding FORCE ROW LEVEL SECURITY;
CREATE POLICY session_binding_owner ON core.session_role_binding TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE TRIGGER authority_fence BEFORE INSERT OR UPDATE OR DELETE ON core.session_role_binding
    FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write();

CREATE FUNCTION int001_private.capture_session_bindings() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    INSERT INTO core.session_role_binding
    SELECT NEW.tenant_id, NEW.id, NEW.user_id, r.id
    FROM gov.role_assignment AS anchor JOIN gov.role_assignment AS r
      ON (r.tenant_id, r.user_id, r.role) = (anchor.tenant_id, anchor.user_id, anchor.role)
    WHERE (anchor.tenant_id, anchor.id, anchor.user_id) = (NEW.tenant_id, NEW.role_assignment_id, NEW.user_id)
      AND r.revoked_at IS NULL AND r.validity @> clock_timestamp();
    IF NOT FOUND THEN RAISE EXCEPTION 'No current session role binding' USING ERRCODE = '42501'; END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER capture_session_bindings AFTER INSERT ON core.session
    FOR EACH ROW EXECUTE FUNCTION int001_private.capture_session_bindings();
INSERT INTO core.session_role_binding SELECT tenant_id,id,user_id,role_assignment_id FROM core.session;

CREATE TABLE int001_private.pre_session (
    tenant_id uuid NOT NULL REFERENCES core.tenant (id) ON DELETE CASCADE,
    token_sha256 bytea NOT NULL CHECK (octet_length(token_sha256) = 32),
    csrf_sha256 bytea NOT NULL CHECK (octet_length(csrf_sha256) = 32),
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, token_sha256)
);
ALTER TABLE int001_private.pre_session ENABLE ROW LEVEL SECURITY;
ALTER TABLE int001_private.pre_session FORCE ROW LEVEL SECURITY;
CREATE POLICY pre_session_owner ON int001_private.pre_session TO qisha_f05_03_owner USING (true) WITH CHECK (true);

CREATE FUNCTION app.int001_m01_prepare(token_digest bytea, csrf_digest bytea, lifetime interval) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
BEGIN
    IF tenant IS NULL OR lifetime IS NULL OR lifetime <= interval '0' THEN RETURN false; END IF;
    DELETE FROM int001_private.pre_session AS p WHERE p.tenant_id = tenant AND p.expires_at <= clock_timestamp();
    INSERT INTO int001_private.pre_session VALUES (tenant, token_digest, csrf_digest, clock_timestamp() + lifetime);
    RETURN true;
END;
$$;

CREATE FUNCTION app.int001_m01_consume_pre_session(token_digest bytea, csrf_digest bytea) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
BEGIN
    DELETE FROM int001_private.pre_session AS p WHERE (p.tenant_id, p.token_sha256, p.csrf_sha256)
        = (tenant, token_digest, csrf_digest) AND p.expires_at > clock_timestamp();
    IF FOUND THEN RETURN 'consumed'; END IF;
    IF EXISTS (SELECT 1 FROM int001_private.pre_session AS p WHERE (p.tenant_id, p.token_sha256) = (tenant, token_digest)
        AND p.expires_at > clock_timestamp()) THEN RETURN 'csrf_rejected'; END IF;
    RETURN 'pre_session_invalid';
END;
$$;

CREATE TABLE audit.session_authority_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    subject_id uuid NOT NULL,
    session_id uuid,
    previous_session_id uuid,
    authorization_ref uuid,
    occurred_at timestamptz NOT NULL,
    action text NOT NULL CHECK (action IN ('sign_in', 'complete_mfa', 'reauthenticate', 'role_switch', 'logout', 'invalidate_account')),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, subject_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, session_id) REFERENCES core.session (tenant_id, id),
    FOREIGN KEY (tenant_id, previous_session_id) REFERENCES core.session (tenant_id, id),
    CHECK ((action = 'invalidate_account') = (authorization_ref IS NOT NULL)),
    CHECK ((action = 'invalidate_account') = (session_id IS NULL))
);
ALTER TABLE audit.session_authority_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.session_authority_event FORCE ROW LEVEL SECURITY;
CREATE POLICY session_authority_event_insert ON audit.session_authority_event FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);
CREATE UNIQUE INDEX session_authority_account_decision ON audit.session_authority_event (tenant_id, authorization_ref)
    WHERE authorization_ref IS NOT NULL;

-- The credential boundary records a sanitized failed attempt even when no
-- account or active session can be established. No caller-provided detail.
CREATE TABLE audit.authentication_failure_event (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    subject_id uuid,
    event_type text NOT NULL,
    reason_code text NOT NULL,
    outcome text NOT NULL DEFAULT 'failed' CHECK (outcome = 'failed'),
    PRIMARY KEY (tenant_id,id),
    FOREIGN KEY (tenant_id,subject_id) REFERENCES core.user_account(tenant_id,id),
    CHECK ((event_type = 'auth.login.failed' AND subject_id IS NULL AND reason_code IN
                ('invalid_credentials','csrf_rejected','pre_session_invalid','mfa_policy_denied'))
        OR (event_type = 'auth.mfa.failed' AND reason_code IN ('csrf_rejected','role_invalid','mfa_rejected'))
        OR (event_type = 'auth.reauth.failed' AND reason_code IN
                ('csrf_rejected','role_invalid','mfa_rejected','reauth_rejected')))
);
ALTER TABLE audit.authentication_failure_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.authentication_failure_event FORCE ROW LEVEL SECURITY;
CREATE POLICY authentication_failure_append ON audit.authentication_failure_event
    FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);

CREATE FUNCTION app.int001_m01_record_auth_failure(event_type text, reason_code text, subject uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
BEGIN
    IF tenant IS NULL THEN RETURN false; END IF;
    INSERT INTO audit.authentication_failure_event (tenant_id,event_type,reason_code,subject_id)
        VALUES (tenant,event_type,reason_code,subject);
    RETURN true;
END;
$$;
REVOKE ALL ON FUNCTION app.int001_m01_record_auth_failure(text,text,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_m01_record_auth_failure(text,text,uuid) TO qisha_int001_m01;

CREATE FUNCTION int001_private.lock_m01_tenant() RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
BEGIN
    IF tenant IS NULL OR current_setting('transaction_isolation') <> 'read committed' THEN RETURN NULL; END IF;
    PERFORM 1 FROM int001_private.authority_fence AS f WHERE f.tenant_id = tenant FOR UPDATE;
    IF NOT FOUND OR app.current_tenant() IS DISTINCT FROM tenant THEN RETURN NULL; END IF;
    RETURN tenant;
END;
$$;

-- Replace the preexisting resolver so pending sessions never authorize a
-- domain action. Both checks and writers take the same tenant row lock.
CREATE OR REPLACE FUNCTION int001_private.lock_session(session_proof text, for_write boolean, csrf_proof text)
RETURNS TABLE (tenant_id uuid, user_id uuid, session_id uuid, auth_epoch bigint, active_role text,
               program_id uuid, cohort_id uuid, group_id uuid, fresh_step_up boolean, csrf_valid boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := app.current_tenant();
DECLARE checked_at timestamptz;
BEGIN
    IF tenant IS NULL OR session_proof IS NULL OR char_length(session_proof) NOT BETWEEN 1 AND 256
       OR current_setting('transaction_isolation') <> 'read committed' THEN RETURN; END IF;
    IF for_write THEN
        PERFORM 1 FROM int001_private.authority_fence AS f WHERE f.tenant_id = tenant FOR UPDATE;
    ELSE
        PERFORM 1 FROM int001_private.authority_fence AS f WHERE f.tenant_id = tenant FOR SHARE;
    END IF;
    IF NOT FOUND OR app.current_tenant() IS DISTINCT FROM tenant THEN RETURN; END IF;
    checked_at := clock_timestamp();
    RETURN QUERY
        SELECT s.tenant_id, s.user_id, s.id, s.auth_epoch, r.role, r.program_id, r.cohort_id, r.group_id,
               coalesce(s.step_up_expires_at > checked_at, false),
               CASE WHEN char_length(csrf_proof) BETWEEN 1 AND 256
                    THEN s.csrf_sha256 = sha256(convert_to(csrf_proof, 'UTF8')) ELSE false END
        FROM core.session AS s
        JOIN core.user_account AS u ON (u.tenant_id, u.id) = (s.tenant_id, s.user_id)
        JOIN LATERAL (
            SELECT r.* FROM core.session_role_binding AS b JOIN gov.role_assignment AS r
                ON (r.tenant_id,r.id,r.user_id) = (b.tenant_id,b.role_assignment_id,b.user_id)
            WHERE (b.tenant_id,b.session_id,b.user_id) = (s.tenant_id,s.id,s.user_id)
              AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
            ORDER BY r.id LIMIT 1
        ) AS r ON true
        WHERE s.tenant_id = tenant AND s.token_sha256 = sha256(convert_to(session_proof, 'UTF8'))
          AND s.revoked_at IS NULL AND NOT s.mfa_pending AND u.active AND u.auth_epoch = s.auth_epoch
          AND s.idle_expires_at > checked_at AND s.absolute_expires_at > checked_at
          AND r.revoked_at IS NULL AND r.validity @> checked_at;
END;
$$;

CREATE FUNCTION app.int001_m01_issue(expected_tenant uuid, subject uuid, expected_epoch bigint, requested_role text,
    token_digest bytea, csrf_digest bytea, idle_window interval, absolute_window interval, require_mfa boolean)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := int001_private.lock_m01_tenant();
DECLARE checked_at timestamptz := clock_timestamp();
DECLARE candidates uuid[];
DECLARE issued uuid;
BEGIN
    IF tenant IS NULL OR tenant IS DISTINCT FROM expected_tenant OR token_digest IS NULL OR csrf_digest IS NULL
       OR octet_length(token_digest) <> 32 OR octet_length(csrf_digest) <> 32
       OR idle_window IS NULL OR idle_window <= interval '0' OR absolute_window IS NULL OR absolute_window < idle_window
       OR require_mfa IS NULL OR (requested_role IN ('OrgAdmin', 'TrainingManager', 'MEOfficer', 'ExpertApprover') AND NOT require_mfa)
       OR NOT EXISTS (SELECT 1 FROM core.user_account AS u WHERE (u.tenant_id, u.id, u.auth_epoch)
              = (tenant, subject, expected_epoch) AND u.active) THEN RETURN NULL; END IF;
    SELECT array_agg(r.id) INTO candidates FROM gov.role_assignment AS r
     WHERE (r.tenant_id, r.user_id, r.role) = (tenant, subject, requested_role)
       AND r.revoked_at IS NULL AND r.validity @> checked_at;
    -- All current bindings are captured by the session insertion trigger.
    IF coalesce(cardinality(candidates), 0) = 0 THEN RETURN NULL; END IF;
    INSERT INTO core.session (tenant_id, id, user_id, role_assignment_id, token_sha256, csrf_sha256,
        auth_epoch, idle_expires_at, absolute_expires_at, mfa_pending, idle_window)
        VALUES (tenant, gen_random_uuid(), subject, candidates[1], token_digest, csrf_digest, expected_epoch,
              checked_at + idle_window, checked_at + absolute_window, require_mfa, idle_window) RETURNING id INTO issued;
    INSERT INTO audit.session_authority_event (tenant_id, subject_id, session_id, occurred_at, action)
        VALUES (tenant, subject, issued, checked_at, 'sign_in');
    RETURN issued;
END;
$$;

CREATE FUNCTION int001_private.rotate_int001_session(source core.session, target_role_id uuid,
    token_digest bytea, csrf_digest bytea, checked_at timestamptz, event_action text,
    step_up_until timestamptz, factor_verified boolean) RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE issued uuid;
BEGIN
    INSERT INTO core.session (tenant_id, id, user_id, role_assignment_id, token_sha256, csrf_sha256,
        auth_epoch, idle_expires_at, absolute_expires_at, step_up_expires_at, step_up_factor_verified, idle_window)
        VALUES (source.tenant_id, gen_random_uuid(), source.user_id, target_role_id, token_digest, csrf_digest,
            source.auth_epoch, least(source.absolute_expires_at,
                coalesce(checked_at + source.idle_window, source.idle_expires_at)), source.absolute_expires_at,
            step_up_until, factor_verified, source.idle_window) RETURNING id INTO issued;
    UPDATE core.session AS s SET revoked_at = checked_at WHERE (s.tenant_id, s.id) = (source.tenant_id, source.id);
    INSERT INTO audit.session_authority_event (tenant_id, subject_id, session_id, previous_session_id, occurred_at, action)
        VALUES (source.tenant_id, source.user_id, issued, source.id, checked_at, event_action);
    RETURN issued;
END;
$$;

CREATE FUNCTION int001_private.m01_transition_candidate(proof_digest bytea, csrf_digest bytea, pending boolean)
RETURNS TABLE (tenant_id uuid, session_id uuid, user_id uuid, auth_epoch bigint, active_role text)
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT s.tenant_id, s.id, s.user_id, s.auth_epoch, r.role
    FROM core.session AS s
    JOIN core.user_account AS u ON (u.tenant_id, u.id) = (s.tenant_id, s.user_id)
    JOIN LATERAL (
            SELECT r.* FROM core.session_role_binding AS b JOIN gov.role_assignment AS r
                ON (r.tenant_id,r.id,r.user_id) = (b.tenant_id,b.role_assignment_id,b.user_id)
            WHERE (b.tenant_id,b.session_id,b.user_id) = (s.tenant_id,s.id,s.user_id)
              AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
            ORDER BY r.id LIMIT 1
        ) AS r ON true
    WHERE (s.tenant_id, s.token_sha256, s.csrf_sha256) = (app.current_tenant(), proof_digest, csrf_digest)
      AND s.mfa_pending = pending AND s.revoked_at IS NULL AND u.active AND u.auth_epoch = s.auth_epoch
      AND s.idle_expires_at > clock_timestamp() AND s.absolute_expires_at > clock_timestamp()
      AND r.revoked_at IS NULL AND r.validity @> clock_timestamp();
$$;

CREATE FUNCTION app.int001_m01_verify_target(proof_digest bytea, csrf_digest bytea, pending boolean)
RETURNS TABLE (tenant_id uuid, session_id uuid, user_id uuid, auth_epoch bigint, active_role text)
LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog AS $$
    SELECT * FROM int001_private.m01_transition_candidate(proof_digest, csrf_digest, pending);
$$;

CREATE FUNCTION app.int001_m01_rotate(proof_digest bytea, proof_csrf_digest bytea, expected_session uuid,
    token_digest bytea, csrf_digest bytea, complete_mfa boolean, step_up_window interval, factor_verified boolean)
RETURNS boolean LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := int001_private.lock_m01_tenant();
DECLARE actor record;
DECLARE source core.session;
DECLARE checked_at timestamptz;
BEGIN
    IF tenant IS NULL OR expected_session IS NULL OR complete_mfa IS NULL OR factor_verified IS NULL
        OR token_digest IS NULL OR csrf_digest IS NULL OR octet_length(token_digest) <> 32 OR octet_length(csrf_digest) <> 32
        OR (complete_mfa AND (NOT factor_verified OR step_up_window IS NOT NULL))
        OR (NOT complete_mfa AND (step_up_window IS NULL OR step_up_window <= interval '0')) THEN RETURN false; END IF;
    SELECT * INTO actor FROM int001_private.m01_transition_candidate(proof_digest, proof_csrf_digest, complete_mfa);
    IF NOT FOUND OR actor.session_id IS DISTINCT FROM expected_session THEN RETURN false; END IF;
    IF actor.active_role IN ('OrgAdmin', 'TrainingManager', 'MEOfficer', 'ExpertApprover') AND NOT factor_verified THEN
        RETURN false;
    END IF;
    checked_at := clock_timestamp();
    SELECT s.* INTO STRICT source FROM core.session AS s WHERE (s.tenant_id, s.id) = (tenant, expected_session);
    SELECT b.role_assignment_id INTO STRICT source.role_assignment_id
        FROM core.session_role_binding AS b JOIN gov.role_assignment AS r
          ON (r.tenant_id,r.id,r.user_id) = (b.tenant_id,b.role_assignment_id,b.user_id)
        WHERE (b.tenant_id,b.session_id) = (tenant,expected_session)
          AND r.revoked_at IS NULL AND r.validity @> checked_at ORDER BY r.id LIMIT 1;
    PERFORM int001_private.rotate_int001_session(source, source.role_assignment_id, token_digest, csrf_digest,
        checked_at, CASE WHEN complete_mfa THEN 'complete_mfa' ELSE 'reauthenticate' END,
        checked_at + step_up_window, NOT complete_mfa AND factor_verified);
    RETURN true;
END;
$$;

CREATE FUNCTION app.int001_logout(session_proof text, csrf_proof text) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND THEN RETURN 'unauthenticated'; END IF;
    IF NOT actor.csrf_valid THEN RETURN 'csrf_rejected'; END IF;
    checked_at := clock_timestamp();
    UPDATE core.session AS s SET revoked_at = checked_at WHERE (s.tenant_id, s.id) = (actor.tenant_id, actor.session_id);
    INSERT INTO audit.session_authority_event (tenant_id, subject_id, session_id, occurred_at, action)
        VALUES (actor.tenant_id, actor.user_id, actor.session_id, checked_at, 'logout');
    RETURN 'revoked';
END;
$$;

CREATE FUNCTION app.int001_touch_session(session_proof text) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, NULL);
    IF NOT FOUND THEN RETURN false; END IF;
    UPDATE core.session AS s SET idle_expires_at = least(s.absolute_expires_at, clock_timestamp() + s.idle_window)
        WHERE (s.tenant_id, s.id) = (actor.tenant_id, actor.session_id) AND s.idle_window IS NOT NULL;
    RETURN true;
END;
$$;

CREATE FUNCTION app.int001_switch_role(session_proof text, csrf_proof text, requested_role text,
    token_digest bytea, csrf_digest bytea) RETURNS text
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE source core.session;
DECLARE checked_at timestamptz;
DECLARE candidates uuid[];
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND THEN RETURN 'unauthenticated'; END IF;
    IF NOT actor.csrf_valid THEN RETURN 'csrf_rejected'; END IF;
    checked_at := clock_timestamp();
    SELECT s.* INTO STRICT source FROM core.session AS s WHERE (s.tenant_id, s.id) = (actor.tenant_id, actor.session_id);
    SELECT array_agg(r.id) INTO candidates FROM gov.role_assignment AS r
        WHERE (r.tenant_id, r.user_id, r.role) = (actor.tenant_id, actor.user_id, requested_role)
          AND r.revoked_at IS NULL AND r.validity @> checked_at;
    IF coalesce(cardinality(candidates), 0) = 0 OR token_digest IS NULL OR csrf_digest IS NULL
        OR octet_length(token_digest) <> 32 OR octet_length(csrf_digest) <> 32 THEN RETURN 'unauthenticated'; END IF;
    IF requested_role IN ('OrgAdmin', 'TrainingManager', 'MEOfficer', 'ExpertApprover')
        AND (NOT source.step_up_factor_verified OR source.step_up_expires_at <= checked_at) THEN RETURN 'reauth_required'; END IF;
    PERFORM int001_private.rotate_int001_session(source, candidates[1], token_digest, csrf_digest,
        checked_at, 'role_switch', source.step_up_expires_at, source.step_up_factor_verified);
    RETURN 'active';
END;
$$;

CREATE FUNCTION app.int001_m01_invalidate_account(expected_tenant uuid, subject uuid, expected_epoch bigint, remains_active boolean,
    decision_ref uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE tenant uuid := int001_private.lock_m01_tenant();
DECLARE checked_at timestamptz := clock_timestamp();
BEGIN
    IF tenant IS NULL OR tenant IS DISTINCT FROM expected_tenant OR decision_ref IS NULL OR remains_active IS NULL THEN RETURN false; END IF;
    UPDATE core.user_account AS u SET auth_epoch = u.auth_epoch + 1, account_version = u.account_version + 1,
        active = remains_active
        WHERE (u.tenant_id, u.id, u.auth_epoch) = (tenant, subject, expected_epoch);
    IF NOT FOUND THEN RETURN false; END IF;
    UPDATE core.session AS s SET revoked_at = checked_at
        WHERE (s.tenant_id, s.user_id) = (tenant, subject) AND s.revoked_at IS NULL;
    INSERT INTO audit.session_authority_event (tenant_id, subject_id, authorization_ref, occurred_at, action)
        VALUES (tenant, subject, decision_ref, checked_at, 'invalidate_account');
    RETURN true;
END;
$$;

REVOKE ALL ON FUNCTION app.int001_logout(text,text), app.int001_touch_session(text), app.int001_switch_role(text,text,text,bytea,bytea),
    app.int001_m01_issue(uuid,uuid,bigint,text,bytea,bytea,interval,interval,boolean),
    app.int001_m01_invalidate_account(uuid,uuid,bigint,boolean,uuid), app.int001_m01_prepare(bytea,bytea,interval),
    app.int001_m01_consume_pre_session(bytea,bytea), app.int001_m01_verify_target(bytea,bytea,boolean),
    app.int001_m01_rotate(bytea,bytea,uuid,bytea,bytea,boolean,interval,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_logout(text,text), app.int001_touch_session(text),
    app.int001_switch_role(text,text,text,bytea,bytea) TO qisha_app;
GRANT EXECUTE ON FUNCTION app.int001_m01_issue(uuid,uuid,bigint,text,bytea,bytea,interval,interval,boolean),
    app.int001_m01_invalidate_account(uuid,uuid,bigint,boolean,uuid), app.int001_m01_prepare(bytea,bytea,interval),
    app.int001_m01_consume_pre_session(bytea,bytea), app.int001_m01_verify_target(bytea,bytea,boolean),
    app.int001_m01_rotate(bytea,bytea,uuid,bytea,bytea,boolean,interval,boolean) TO qisha_int001_m01;

CREATE FUNCTION app.int001_session_bindings(proof text)
RETURNS TABLE (assignment_id uuid, program_id uuid, cohort_id uuid, group_id uuid)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN RETURN; END IF;
    RETURN QUERY SELECT r.id,r.program_id,r.cohort_id,r.group_id
        FROM core.session_role_binding AS b JOIN gov.role_assignment AS r
          ON (r.tenant_id,r.id,r.user_id) = (b.tenant_id,b.role_assignment_id,b.user_id)
        WHERE (b.tenant_id,b.session_id,b.user_id) = (actor.tenant_id,actor.session_id,actor.user_id)
          AND r.revoked_at IS NULL AND r.validity @> clock_timestamp() ORDER BY r.id;
END;
$$;
REVOKE ALL ON FUNCTION app.int001_session_bindings(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_session_bindings(text) TO qisha_app;

CREATE FUNCTION int001_private.session_scope(tenant uuid, session uuid, program uuid, cohort uuid, group_scope uuid)
RETURNS TABLE (program_id uuid, cohort_id uuid, group_id uuid)
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT r.program_id,r.cohort_id,r.group_id
    FROM core.session_role_binding AS b JOIN gov.role_assignment AS r
      ON (r.tenant_id,r.id,r.user_id) = (b.tenant_id,b.role_assignment_id,b.user_id)
    WHERE (b.tenant_id,b.session_id) = (tenant,session)
      AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
      AND (r.program_id IS NULL OR r.program_id = program)
      AND (r.cohort_id IS NULL OR r.cohort_id = cohort)
      AND (r.group_id IS NULL OR r.group_id = group_scope)
    ORDER BY r.group_id NULLS LAST,r.cohort_id NULLS LAST,r.program_id NULLS LAST,r.id LIMIT 1;
$$;
RESET ROLE;
