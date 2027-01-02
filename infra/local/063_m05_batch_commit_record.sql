-- PR51: the order in which batches of a program were committed, and the occasions that each one
-- holds for each trainee. Disposable profile only. Requires 062_m06_observation_lineage.sql.
--
-- The commit itself writes both records. A batch committed earlier has none, and a reader must
-- treat a missing record as no proof. The record does not say that one batch corrects another:
-- no contract gives a request a field for that.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

CREATE SEQUENCE "import".batch_commit_seq;
REVOKE ALL ON SEQUENCE "import".batch_commit_seq FROM PUBLIC;
CREATE TABLE "import".batch_commit (
    tenant_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    program_id uuid NOT NULL,
    commit_seq bigint NOT NULL UNIQUE,
    -- False when a row names nobody on the frozen roster, so the member record may be incomplete.
    attributed boolean NOT NULL,
    PRIMARY KEY (tenant_id, batch_id),
    FOREIGN KEY (tenant_id, batch_id) REFERENCES "import".import_batch (tenant_id, id)
);
CREATE TABLE "import".batch_commit_member (
    tenant_id uuid NOT NULL,
    batch_id uuid NOT NULL,
    trainee_id text NOT NULL,
    occasions text[] NOT NULL,
    PRIMARY KEY (tenant_id, batch_id, trainee_id),
    FOREIGN KEY (tenant_id, batch_id) REFERENCES "import".batch_commit (tenant_id, batch_id)
);
CREATE FUNCTION "import".reject_commit_record_change() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Import history is append-only' USING ERRCODE = '42501';
END $$;
-- No command may empty these tables. A superuser could drop this trigger anyway, and resetting a
-- disposable database empties their parent tables with CASCADE, so only a superuser passes.
CREATE FUNCTION "import".reject_commit_truncate() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT (SELECT r.rolsuper FROM pg_roles r WHERE r.rolname = current_user) THEN
        RAISE EXCEPTION 'Import history is append-only' USING ERRCODE = '42501';
    END IF;
    RETURN NULL;
END $$;
DO $$
DECLARE made regclass;
BEGIN
    FOREACH made IN ARRAY ARRAY['"import".batch_commit', '"import".batch_commit_member']::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', made);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', made);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())', made);
        EXECUTE format('CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION "import".reject_commit_record_change()', made);
        EXECUTE format('CREATE TRIGGER immutable_history_all BEFORE TRUNCATE ON %s
            FOR EACH STATEMENT EXECUTE FUNCTION "import".reject_commit_truncate()', made);
        EXECUTE format('REVOKE ALL ON %s FROM PUBLIC, qisha_app, qisha_worker', made);
    END LOOP;
END $$;

CREATE FUNCTION "import".record_batch_commit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE eligible jsonb := NEW.destination#>'{validation,eligible}'; known boolean;
BEGIN
    -- Held to the end of the transaction, so a lower number is always the earlier commit.
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.tenant_id::text || ':' || NEW.program_id::text, 63));
    INSERT INTO measure.aggregate_read_context
    VALUES (pg_backend_pid(), txid_current(), NEW.tenant_id, NEW.program_id, NEW.id, NEW.id, NEW.id)
    ON CONFLICT DO NOTHING;
    SELECT coalesce(bool_and(eligible->>(r.cells->>'trainee_pseudo_id') IS NOT NULL
                             AND r.cells->>'occasion' IS NOT NULL), false) INTO known
    FROM "import".source_record r WHERE (r.tenant_id, r.batch_id) = (NEW.tenant_id, NEW.id);
    INSERT INTO "import".batch_commit
    VALUES (NEW.tenant_id, NEW.id, NEW.program_id, nextval('"import".batch_commit_seq'), known);
    -- Every row counts, whatever its fate: a rejected or incomplete row still shows what was meant.
    INSERT INTO "import".batch_commit_member
    SELECT NEW.tenant_id, NEW.id, eligible->>(r.cells->>'trainee_pseudo_id'),
           array_agg(DISTINCT r.cells->>'occasion' ORDER BY r.cells->>'occasion')
    FROM "import".source_record r
    WHERE (r.tenant_id, r.batch_id) = (NEW.tenant_id, NEW.id)
      AND eligible->>(r.cells->>'trainee_pseudo_id') IS NOT NULL AND r.cells->>'occasion' IS NOT NULL
    GROUP BY 3;
    DELETE FROM measure.aggregate_read_context c
    WHERE c.backend = pg_backend_pid() AND c.transaction_id = txid_current() AND c.run_id = NEW.id;
    RETURN NULL;
END $$;
REVOKE ALL ON FUNCTION "import".record_batch_commit(), "import".reject_commit_record_change(), "import".reject_commit_truncate()
    FROM PUBLIC, qisha_app, qisha_worker;
CREATE TRIGGER batch_committed AFTER UPDATE ON "import".import_batch FOR EACH ROW
    WHEN (session_user = 'qisha_worker' AND NEW.state = 'committed' AND OLD.state IS DISTINCT FROM NEW.state)
    EXECUTE FUNCTION "import".record_batch_commit();
RESET ROLE;
