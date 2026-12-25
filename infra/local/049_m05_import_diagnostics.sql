-- FR-107 / AC-107: uploaded header order and complete row diagnostics.
-- Disposable L2 only. Requires 008_s1_bl_025_import.sql.
-- Stores positions, permitted header names, codes and fates; never a cell value.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
-- NULL means the file was staged before this migration and its order is unknown.
ALTER TABLE "import".import_batch ADD COLUMN header_order text[];
GRANT UPDATE (header_order) ON "import".import_batch TO qisha_app;
ALTER TABLE "import".row_diagnostic
    ADD COLUMN column_position integer CHECK (column_position > 0),
    ADD COLUMN permitted_header text,
    ADD COLUMN fate text CHECK (fate IN
        ('accepted','rejected','quarantined_conflict','missing_incomplete','duplicate_collapsed'));
RESET ROLE;
-- Forced RLS hides these rows from the owner; the migration login backfills them.
UPDATE "import".row_diagnostic d
SET fate=b.validation->'result'->'fates'->>(d.row_locator-1)
FROM "import".import_batch b WHERE (b.tenant_id,b.id)=(d.tenant_id,d.batch_id);
SET ROLE qisha_f05_03_owner;
ALTER TABLE "import".row_diagnostic ALTER COLUMN fate SET NOT NULL;

CREATE FUNCTION "import".guard_header_order() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog AS $$
BEGIN
    IF OLD.state='awaiting_upload' AND NEW.state='staged' THEN
        IF NEW.header_order IS NULL OR array_ndims(NEW.header_order) IS DISTINCT FROM 1
           OR (SELECT count(DISTINCT h) FROM unnest(NEW.header_order) h)
                <> cardinality(NEW.header_order)
           OR EXISTS (
                SELECT FROM unnest(NEW.header_order) h WHERE NOT EXISTS (
                    SELECT FROM defs.import_template_version t
                    WHERE (t.tenant_id,t.id)=(NEW.tenant_id,NEW.template_id)
                      AND t.content->'fields'->h->>'classification'
                            IN ('required','optional','session_bound')
                      AND t.content->'fields'->h->>'sensitivity' IS DISTINCT FROM 'S4')) THEN
            RAISE EXCEPTION 'Permitted header order required' USING ERRCODE='23514';
        END IF;
    ELSIF NEW.header_order IS DISTINCT FROM OLD.header_order THEN
        RAISE EXCEPTION 'Header order is fixed at staging' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION "import".guard_header_order() FROM PUBLIC;
CREATE TRIGGER batch_header_order BEFORE UPDATE ON "import".import_batch
    FOR EACH ROW EXECUTE FUNCTION "import".guard_header_order();

-- A named column must be an uploaded permitted header at its uploaded position.
CREATE FUNCTION "import".guard_diagnostic_column() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog AS $$
DECLARE uploaded text[];
BEGIN
    IF NEW.permitted_header IS NULL THEN
        IF NEW.column_position IS NOT NULL THEN
            RAISE EXCEPTION 'Diagnostic column mismatch' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    SELECT b.header_order INTO uploaded FROM "import".import_batch b
    WHERE (b.tenant_id,b.id)=(NEW.tenant_id,NEW.batch_id);
    IF NEW.column_position IS DISTINCT FROM array_position(uploaded,NEW.permitted_header)
       OR (uploaded IS NOT NULL AND NEW.column_position IS NULL)
       OR uploaded IS NULL AND NOT EXISTS (
            SELECT FROM "import".source_record r
            WHERE (r.tenant_id,r.batch_id,r.row_locator)=(NEW.tenant_id,NEW.batch_id,NEW.row_locator)
              AND r.cells ? NEW.permitted_header) THEN
        RAISE EXCEPTION 'Diagnostic column mismatch' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION "import".guard_diagnostic_column() FROM PUBLIC;
CREATE TRIGGER diagnostic_column BEFORE INSERT ON "import".row_diagnostic
    FOR EACH ROW EXECUTE FUNCTION "import".guard_diagnostic_column();
RESET ROLE;
