-- S-04: project the current principal's session without exposing stored proofs.
SET ROLE qisha_f05_03_owner;

CREATE FUNCTION app.int001_describe_session(session_proof text, csrf_proof text)
RETURNS TABLE (tenant_id uuid, user_id uuid, auth_epoch bigint, active_role text,
               available_roles text[], tenant_display_name text, csrf_valid boolean)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND THEN RETURN; END IF;
    checked_at := clock_timestamp();

    UPDATE core.session AS s
        SET idle_expires_at = least(s.absolute_expires_at, checked_at + s.idle_window)
        WHERE (s.tenant_id, s.id) = (actor.tenant_id, actor.session_id)
          AND s.idle_window IS NOT NULL;

    RETURN QUERY
        SELECT actor.tenant_id, actor.user_id, actor.auth_epoch, actor.active_role,
               ARRAY(SELECT DISTINCT r.role FROM gov.role_assignment AS r
                     WHERE (r.tenant_id, r.user_id) = (actor.tenant_id, actor.user_id)
                       AND r.revoked_at IS NULL AND r.validity @> checked_at
                     ORDER BY r.role),
               t.label, actor.csrf_valid
        FROM core.tenant AS t
        WHERE t.id = actor.tenant_id AND t.data_level = 'L2 SYNTHETIC';
END;
$$;

REVOKE ALL ON FUNCTION app.int001_describe_session(text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_describe_session(text,text) TO qisha_app;
RESET ROLE;
