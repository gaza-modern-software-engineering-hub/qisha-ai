-- Require the final lease check in the standalone COMMIT command.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

SET ROLE qisha_f05_03_owner;

CREATE OR REPLACE FUNCTION f05_03_private.check_worker_effect() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog
AS $$
DECLARE
    job core.job := f05_03_private.bound_job();
BEGIN
    -- PostgreSQL can fire deferred triggers before commit under SET CONSTRAINTS.
    -- Accept only an entire standalone COMMIT command, including on psql.
    IF (current_query() COLLATE "C") !~* '^[[:space:]]*COMMIT[[:space:]]*;?[[:space:]]*$'
       OR job.state IS DISTINCT FROM 'succeeded'
       OR job.completed_xid IS DISTINCT FROM pg_current_xact_id_if_assigned()
       OR job.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'Worker effect requires a live lease at commit' USING ERRCODE = '42501';
    END IF;

    IF (TG_TABLE_NAME = 'cohort' AND job.cohort_id IS DISTINCT FROM NEW.id)
       OR (TG_TABLE_NAME = 'job' AND job.id IS DISTINCT FROM NEW.id) THEN
        RAISE EXCEPTION 'Worker effect is outside the leased job' USING ERRCODE = '42501';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER worker_completion_requires_live_lease
AFTER UPDATE ON core.job DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
WHEN (session_user = 'qisha_worker' AND NEW.state = 'succeeded')
EXECUTE FUNCTION f05_03_private.check_worker_effect();

RESET ROLE;
