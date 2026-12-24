-- Controlled disposable profile: per-user display preferences (API-S-09).
-- Depends on the INT-001 session authority (007, 009) and the M12 event table (013).
-- A row holds only what its user chose. NULL means not chosen.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
CREATE SCHEMA m15_private AUTHORIZATION qisha_f05_03_owner;
REVOKE ALL ON SCHEMA m15_private FROM PUBLIC;
SET ROLE qisha_f05_03_owner;

CREATE TABLE m15_private.user_preference (
 tenant_id uuid NOT NULL,
 user_id uuid NOT NULL,
 locale text CHECK (locale IN ('ar','en')),
 digits text CHECK (digits IN ('western','arabic_indic')),
 PRIMARY KEY (tenant_id, user_id),
 FOREIGN KEY (tenant_id, user_id) REFERENCES core.user_account (tenant_id, id),
 CHECK (locale IS NOT NULL OR digits IS NOT NULL)
);
-- The account resolved from the session proof, for the current transaction only.
CREATE TABLE m15_private.request_actor (
 backend_pid integer PRIMARY KEY,
 transaction_id xid8 NOT NULL,
 tenant_id uuid NOT NULL,
 user_id uuid NOT NULL
);

ALTER TABLE m15_private.user_preference ENABLE ROW LEVEL SECURITY;
ALTER TABLE m15_private.user_preference FORCE ROW LEVEL SECURITY;
ALTER TABLE m15_private.request_actor ENABLE ROW LEVEL SECURITY;
ALTER TABLE m15_private.request_actor FORCE ROW LEVEL SECURITY;
CREATE POLICY own_backend ON m15_private.request_actor TO qisha_f05_03_owner
 USING (backend_pid = pg_backend_pid())
 WITH CHECK (backend_pid = pg_backend_pid() AND tenant_id = app.current_tenant());

CREATE FUNCTION m15_private.current_actor() RETURNS uuid
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
 SELECT a.user_id FROM m15_private.request_actor a
  WHERE a.backend_pid = pg_backend_pid() AND a.transaction_id = pg_current_xact_id_if_assigned()
    AND a.tenant_id = app.current_tenant()
$$;
CREATE POLICY own_preference ON m15_private.user_preference TO qisha_f05_03_owner
 USING (tenant_id = app.current_tenant() AND user_id = m15_private.current_actor())
 WITH CHECK (tenant_id = app.current_tenant() AND user_id = m15_private.current_actor());
REVOKE ALL ON m15_private.user_preference, m15_private.request_actor FROM PUBLIC, qisha_app;
REVOKE ALL ON FUNCTION m15_private.current_actor() FROM PUBLIC, qisha_app;

-- Last write wins per field; a NULL argument leaves the field unchanged.
-- A denial returns a code, so that its event commits with the transaction.
CREATE FUNCTION app.m15_patch_preference(proof text, csrf text, p_locale text, p_digits text, p_field_refused boolean)
RETURNS TABLE (outcome text, locale text, digits text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record; denial text;
BEGIN
 SELECT * INTO actor FROM app.lock_int001_session(proof);
 IF NOT FOUND THEN RETURN QUERY SELECT 'unauthenticated', NULL::text, NULL::text; RETURN; END IF;
 IF NOT app.int001_csrf_valid(proof, csrf) THEN denial := 'csrf_rejected';
 ELSIF p_field_refused IS DISTINCT FROM false THEN denial := 'field_not_permitted'; END IF;
 IF denial IS NOT NULL THEN
  INSERT INTO audit.audit_event(tenant_id,id,occurred_at,event_type,actor_id,actor_role,action,outcome,reason_code)
  VALUES(actor.tenant_id,gen_random_uuid()::text,clock_timestamp(),'access.decision',
      actor.user_id::text,actor.active_role,'updatePreferences','denied',denial);
  RETURN QUERY SELECT denial, NULL::text, NULL::text; RETURN;
 END IF;
 INSERT INTO m15_private.request_actor AS a VALUES
  (pg_backend_pid(), pg_current_xact_id(), actor.tenant_id, actor.user_id)
 ON CONFLICT (backend_pid) DO UPDATE SET transaction_id = excluded.transaction_id,
  tenant_id = excluded.tenant_id, user_id = excluded.user_id;
 IF p_locale IS NOT NULL OR p_digits IS NOT NULL THEN
  INSERT INTO m15_private.user_preference AS p VALUES (actor.tenant_id, actor.user_id, p_locale, p_digits)
  ON CONFLICT ON CONSTRAINT user_preference_pkey DO UPDATE SET
   locale = coalesce(excluded.locale, p.locale), digits = coalesce(excluded.digits, p.digits);
 END IF;
 RETURN QUERY SELECT 'ok', p.locale, p.digits FROM (SELECT 1) one
  LEFT JOIN m15_private.user_preference p ON (p.tenant_id, p.user_id) = (actor.tenant_id, actor.user_id);
 DELETE FROM m15_private.request_actor a WHERE a.backend_pid = pg_backend_pid();
END $$;
REVOKE ALL ON FUNCTION app.m15_patch_preference(text,text,text,text,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m15_patch_preference(text,text,text,text,boolean) TO qisha_app;
RESET ROLE;
