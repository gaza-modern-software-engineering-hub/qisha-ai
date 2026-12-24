-- Administrative bootstrap, run ONCE by a database administrator after the migrations (safe to repeat). It separates duties beside the runtime logins:
--   qisha_owner   owns the schema and applies later migrations; not superuser, no BYPASSRLS, cannot log in (grant it to the migration login)
--   qisha_monitor may call health_counts() only: job states and counts, no rows
--   qisha_backup  may read everything for pg_dump --role=qisha_backup; needs BYPASSRLS because row-level security is forced; cannot write
-- Creating these roles, and migrations 0001 and 0002, need an administrator. Runtime (API, worker) never does.
DO $$ BEGIN CREATE ROLE qisha_owner NOLOGIN NOSUPERUSER NOBYPASSRLS; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE qisha_monitor NOLOGIN NOSUPERUSER NOBYPASSRLS; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$;
DO $$ BEGIN CREATE ROLE qisha_backup NOLOGIN NOSUPERUSER BYPASSRLS; EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$;
GRANT pg_read_all_data TO qisha_backup;

-- owned by the administrator, so that it can count across tenants without giving anyone the rows
CREATE OR REPLACE FUNCTION qisha_ml.health_counts() RETURNS TABLE (item text, value bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, qisha_ml AS $$
  SELECT 'jobs_' || state, count(*) FROM qisha_ml.jobs GROUP BY state
  UNION ALL SELECT 'workers_seen_last_minute', count(*) FROM qisha_ml.worker_heartbeats WHERE seen_at > now() - interval '1 minute'
$$;
REVOKE ALL ON FUNCTION qisha_ml.health_counts() FROM PUBLIC;
GRANT USAGE ON SCHEMA qisha_ml TO qisha_monitor;
GRANT EXECUTE ON FUNCTION qisha_ml.health_counts() TO qisha_monitor;

ALTER SCHEMA qisha_ml OWNER TO qisha_owner;
DO $$ DECLARE t text; BEGIN
  FOR t IN SELECT format('%I.%I', schemaname, tablename) FROM pg_tables WHERE schemaname = 'qisha_ml' OR (schemaname = 'public' AND tablename = 'alembic_version') LOOP
    EXECUTE 'ALTER TABLE ' || t || ' OWNER TO qisha_owner';
  END LOOP;
END $$;
GRANT USAGE ON SCHEMA public TO qisha_owner;
