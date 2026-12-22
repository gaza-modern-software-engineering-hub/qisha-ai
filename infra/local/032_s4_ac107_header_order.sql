-- AC-107 original uploaded header order for diagnostics (disposable only).
-- Only validated permitted template header names are preserved, never
-- prohibited/undeclared header text or cell values, so API-I-05 can
-- report the actual uploaded column position.
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'disposable cluster required';
    END IF;
END
$$;
SET ROLE qisha_f05_03_owner;
ALTER TABLE "import".import_batch
    ADD COLUMN IF NOT EXISTS header_order jsonb;
ALTER TABLE "import".import_batch
    DROP CONSTRAINT IF EXISTS import_batch_header_order_check;
ALTER TABLE "import".import_batch
    ADD CONSTRAINT import_batch_header_order_check CHECK (
        header_order IS NULL
        OR header_order::text ~
           '^\[(("[A-Za-z][A-Za-z0-9_]{0,63}")(, "[A-Za-z][A-Za-z0-9_]{0,63}")*)?\]$');
GRANT UPDATE (header_order) ON "import".import_batch TO qisha_app;
RESET ROLE;
