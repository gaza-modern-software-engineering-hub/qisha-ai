-- Signed tenant context (see svc_context.py). Applied by an administrator with `svc_admin.py enable-tenant-context`; safe to repeat.
-- The keys are readable only by their owner and the function below. Leave them out of dumps (--exclude-table-data=qisha_ml.context_keys) and enable again after a restore.
CREATE TABLE IF NOT EXISTS qisha_ml.context_keys (key bytea PRIMARY KEY CHECK (length(key) = 32));
REVOKE ALL ON qisha_ml.context_keys FROM PUBLIC;

CREATE OR REPLACE FUNCTION qisha_ml.hmac_sha256(k bytea, m bytea) RETURNS bytea LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE SET search_path = pg_catalog AS $$
DECLARE inner_key bytea := k || decode(repeat('00', 64 - length(k)), 'hex'); outer_key bytea;
BEGIN
  outer_key := inner_key;
  FOR i IN 0..63 LOOP
    inner_key := set_byte(inner_key, i, get_byte(inner_key, i) # 54);
    outer_key := set_byte(outer_key, i, get_byte(outer_key, i) # 92);
  END LOOP;
  RETURN sha256(outer_key || sha256(inner_key || m));
END $$;

-- PARALLEL RESTRICTED: pg_backend_pid() must be that of the session, not of a parallel worker
CREATE OR REPLACE FUNCTION qisha_ml.signed_tenant() RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER PARALLEL RESTRICTED SET search_path = pg_catalog, qisha_ml AS $$
DECLARE t text := current_setting('app.tenant_id', true); parts text[] := string_to_array(coalesce(current_setting('app.tenant_sig', true), ''), ':');
BEGIN
  IF coalesce(t, '') = '' OR coalesce(array_length(parts, 1), 0) <> 2 OR parts[1] !~ '^[0-9]{1,12}$' THEN RETURN NULL; END IF;
  IF parts[1]::bigint < extract(epoch FROM now()) THEN RETURN NULL; END IF;
  IF EXISTS (SELECT 1 FROM qisha_ml.context_keys c WHERE encode(qisha_ml.hmac_sha256(c.key, convert_to(t || '|' || pg_backend_pid() || '|' || parts[1], 'UTF8')), 'hex') = parts[2]) THEN
    RETURN t;
  END IF;
  RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION qisha_ml.signed_tenant() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION qisha_ml.signed_tenant() TO qisha_app, qisha_deleter;

-- RESTRICTIVE: added on top of the existing tenant policies, never replacing them. The worker keeps claiming jobs across tenants.
DO $$ DECLARE t text; worker text; BEGIN
  FOR t IN SELECT DISTINCT tablename FROM pg_policies WHERE schemaname = 'qisha_ml' AND policyname = tablename || '_tenant' LOOP
    worker := CASE WHEN t = 'jobs' THEN 'pg_has_role(current_user, ''qisha_worker'', ''member'') OR ' ELSE '' END;
    EXECUTE format('DROP POLICY IF EXISTS ctx_signed ON qisha_ml.%I', t);
    EXECUTE format('CREATE POLICY ctx_signed ON qisha_ml.%I AS RESTRICTIVE TO qisha_app, qisha_deleter USING (%stenant_id = (SELECT qisha_ml.signed_tenant())) '
                   'WITH CHECK (%stenant_id = (SELECT qisha_ml.signed_tenant()))', t, worker, worker);
  END LOOP;
END $$;
