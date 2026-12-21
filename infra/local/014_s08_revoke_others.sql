-- S-08: revoke all other sessions of the caller (fresh step-up required).
ALTER TABLE audit.session_authority_event
    DROP CONSTRAINT session_authority_event_action_check;
ALTER TABLE audit.session_authority_event
    ADD CONSTRAINT session_authority_event_action_check CHECK (action IN
        ('sign_in','complete_mfa','reauthenticate','role_switch','logout',
         'invalidate_account','revoke_others'));

CREATE FUNCTION app.int001_revoke_others(session_proof text, csrf_proof text)
RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE checked_at timestamptz;
DECLARE revoked integer;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND OR NOT actor.csrf_valid THEN RETURN NULL; END IF;
    IF NOT actor.fresh_step_up THEN RETURN NULL; END IF;
    checked_at := clock_timestamp();
    UPDATE core.session AS s SET revoked_at = checked_at
     WHERE s.tenant_id = actor.tenant_id AND s.user_id = actor.user_id
       AND s.id <> actor.session_id AND s.revoked_at IS NULL;
    GET DIAGNOSTICS revoked = ROW_COUNT;
    INSERT INTO audit.session_authority_event
        (tenant_id, subject_id, session_id, occurred_at, action)
        VALUES (actor.tenant_id, actor.user_id, actor.session_id,
                checked_at, 'revoke_others');
    RETURN revoked;
END;
$$;
REVOKE ALL ON FUNCTION app.int001_revoke_others(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_revoke_others(text,text) TO qisha_app;
