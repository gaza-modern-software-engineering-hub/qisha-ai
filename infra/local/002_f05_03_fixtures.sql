-- Test-only adapters and newly authored L2 SYNTHETIC data. Apply with the schema.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

CREATE SCHEMA f05_03_test;
REVOKE ALL ON SCHEMA f05_03_test FROM PUBLIC;

CREATE FUNCTION f05_03_test.reset_fixture() RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog
AS $$
DECLARE
    tenant_a constant uuid := 'f0503000-0000-4000-8000-00000000000a';
    tenant_b constant uuid := 'f0503000-0000-4000-8000-00000000000b';
    shared_cohort constant uuid := 'f0503000-0000-4000-8000-000000000010';
    shared_program constant uuid := 'f0503000-0000-4000-8000-000000000011';
    foreign_program constant uuid := 'f0503000-0000-4000-8000-000000000020';
    shared_job constant uuid := 'f0503000-0000-4000-8000-000000000030';
BEGIN
    -- Run serially on the disposable database, including dependent exercise tables.
    TRUNCATE f05_03_private.binding, f05_03_private.session_grant,
        core.job, core.cohort, core.program, core.tenant CASCADE;
    INSERT INTO core.tenant (id, label, data_level) VALUES
        (tenant_a, 'Synthetic institution A', 'L2 SYNTHETIC'),
        (tenant_b, 'Synthetic institution B', 'L2 SYNTHETIC');
    INSERT INTO core.program (tenant_id, id, program_code, program_version) VALUES
        (tenant_a, shared_program, 'L2-Program-A', 1),
        (tenant_b, shared_program, 'L2-Program-B', 1),
        (tenant_b, foreign_program, 'L2-Program-B-Only', 1);
    INSERT INTO core.cohort (tenant_id, id, program_id, cohort_code, period) VALUES
        (tenant_a, shared_cohort, shared_program, 'L2-A', '[2030-01-01,2030-02-01)'),
        (tenant_b, shared_cohort, shared_program, 'L2-B', '[2030-01-01,2030-02-01)');
    INSERT INTO core.job (tenant_id, id, cohort_id) VALUES
        (tenant_a, shared_job, shared_cohort), (tenant_b, shared_job, shared_cohort);
    INSERT INTO f05_03_private.session_grant (digest, tenant_id, login_role, expires_at) VALUES
        (sha256(convert_to('l2-session-a', 'UTF8')), tenant_a, 'qisha_app', clock_timestamp() + interval '5 minutes'),
        (sha256(convert_to('l2-session-b', 'UTF8')), tenant_b, 'qisha_app', clock_timestamp() + interval '5 minutes');
END;
$$;

CREATE FUNCTION f05_03_test.claim_worker_lease() RETURNS void
LANGUAGE sql VOLATILE SET search_path = pg_catalog
AS $$
    SELECT f05_03_private.claim_job(
        'f0503000-0000-4000-8000-00000000000a', 'f0503000-0000-4000-8000-000000000030',
        sha256(convert_to('l2-worker-lease', 'UTF8')));
$$;

REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA f05_03_test FROM PUBLIC;
