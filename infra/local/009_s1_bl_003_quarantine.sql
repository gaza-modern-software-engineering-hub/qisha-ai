-- S1-BL-003 (S1 thin cut): quarantine cases and reasoned status events.
-- Disposable L2 only. Requires 008_s1_bl_025_import.sql.
-- Resolution/escalation writes are S2 (after BL-008): no app UPDATE grant
-- is created here, so a case can only be opened by the leased worker and
-- read within tenant scope.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
ALTER TABLE "import".record_status_event
    ADD COLUMN reason_code text CHECK (reason_code ~ '^(IMP|EX)-[A-Z0-9-]+$'),
    ADD COLUMN provenance text NOT NULL DEFAULT 'validation'
        CHECK (provenance IN ('validation','commit','correction','quarantine'));
CREATE TABLE "import".quarantine_case (
    tenant_id uuid NOT NULL, batch_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    conceptual_key_sha256 text NOT NULL
        CHECK (conceptual_key_sha256 ~ '^[a-f0-9]{64}$'),
    state text NOT NULL DEFAULT 'open'
        CHECK (state IN ('open','escalated','resolved')),
    decision text CHECK (decision IN ('accept_record','reject_all')),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    created_version bigint NOT NULL,
    PRIMARY KEY (tenant_id,id),
    UNIQUE (tenant_id,batch_id,conceptual_key_sha256,created_version),
    UNIQUE (tenant_id,id,batch_id),
    CHECK ((state='resolved') = (decision IS NOT NULL)),
    FOREIGN KEY (tenant_id,batch_id) REFERENCES "import".import_batch
);
CREATE TABLE "import".quarantine_case_record (
    tenant_id uuid, case_id uuid, batch_id uuid NOT NULL, row_locator integer,
    PRIMARY KEY (tenant_id,case_id,row_locator),
    FOREIGN KEY (tenant_id,case_id,batch_id)
        REFERENCES "import".quarantine_case (tenant_id,id,batch_id),
    FOREIGN KEY (tenant_id,batch_id,row_locator)
        REFERENCES "import".source_record
);
ALTER TABLE "import".quarantine_case ENABLE ROW LEVEL SECURITY;
ALTER TABLE "import".quarantine_case FORCE ROW LEVEL SECURITY;
ALTER TABLE "import".quarantine_case_record ENABLE ROW LEVEL SECURITY;
ALTER TABLE "import".quarantine_case_record FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON "import".quarantine_case TO qisha_app
    USING (tenant_id=app.current_tenant());
CREATE POLICY tenant ON "import".quarantine_case_record TO qisha_app
    USING (tenant_id=app.current_tenant());
GRANT SELECT ON "import".quarantine_case,"import".quarantine_case_record
    TO qisha_app;
GRANT INSERT,SELECT,DELETE ON "import".quarantine_case,
    "import".quarantine_case_record TO qisha_worker;
GRANT SELECT,DELETE ON "import".record_status_event TO qisha_worker;
CREATE POLICY leased_cases ON "import".quarantine_case TO qisha_worker
    USING ((tenant_id,batch_id) IN
        (SELECT tenant_id,id FROM "import".import_batch WHERE state='validating'))
    WITH CHECK (state='open' AND version=1 AND (tenant_id,batch_id,created_version) IN
        (SELECT tenant_id,id,version + 1 FROM "import".import_batch WHERE state='validating'));
CREATE POLICY commit_case_records ON "import".quarantine_case_record
    FOR SELECT TO qisha_worker
    USING ((tenant_id,batch_id) IN
        (SELECT tenant_id,id FROM "import".import_batch WHERE state='commit_pending'));
CREATE POLICY leased_case_records ON "import".quarantine_case_record
    TO qisha_worker
    USING ((tenant_id,batch_id) IN
        (SELECT tenant_id,id FROM "import".import_batch WHERE state='validating'))
    WITH CHECK ((tenant_id,batch_id) IN
        (SELECT tenant_id,id FROM "import".import_batch WHERE state='validating'));
CREATE POLICY leased_events_read ON "import".record_status_event
    FOR SELECT TO qisha_worker
    USING ((tenant_id,batch_id) IN (SELECT tenant_id,id FROM "import".import_batch));
CREATE POLICY leased_events_delete ON "import".record_status_event
    FOR DELETE TO qisha_worker
    USING ((tenant_id,batch_id) IN
        (SELECT tenant_id,id FROM "import".import_batch WHERE state='validating'));
-- Initial (validation) status events join the existing commit-phase insert.
DROP POLICY leased_events ON "import".record_status_event;
CREATE POLICY leased_events ON "import".record_status_event
    FOR INSERT TO qisha_worker WITH CHECK (
    (tenant_id,batch_id) IN (SELECT tenant_id,id FROM "import".import_batch
                             WHERE state IN ('validating','commit_pending')));
CREATE CONSTRAINT TRIGGER fence_quarantine_case
    AFTER INSERT OR DELETE ON "import".quarantine_case
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION "import".fence();
CREATE CONSTRAINT TRIGGER fence_quarantine_record
    AFTER INSERT OR DELETE ON "import".quarantine_case_record
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION "import".fence();
CREATE CONSTRAINT TRIGGER fence_status_delete
    AFTER DELETE ON "import".record_status_event
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    EXECUTE FUNCTION "import".fence();
CREATE FUNCTION app.status_read_role(program uuid, cohort uuid, operation text,
                                     tenant uuid, actor uuid) RETURNS text
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT s.active_role
    FROM app.lock_int001_session(current_setting('qisha.import_session_proof', true)) s
    WHERE s.tenant_id=tenant AND s.user_id=actor AND s.group_id IS NULL
      AND (s.program_id IS NULL OR s.program_id=program)
      AND (s.cohort_id IS NULL OR s.cohort_id=cohort)
      AND EXISTS (
          SELECT FROM app.int001_staff_assignments(current_setting('qisha.import_session_proof', true)) a
          WHERE (a.tenant_id,a.user_id,a.program_id,a.cohort_id)
                  = (tenant,actor,program,cohort)
            AND a.group_id IS NULL
            AND CASE s.active_role
                  WHEN 'MEOfficer' THEN a.duty='me' AND operation IN ('quarantine','case','trainees')
                  WHEN 'TrainingManager' THEN a.duty='manager' AND operation IN ('quarantine','trainees')
                  WHEN 'Trainer' THEN a.duty='trainer' AND operation='trainees'
                  ELSE false
                END
      )
$$;
REVOKE ALL ON FUNCTION app.status_read_role(uuid,uuid,text,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.status_read_role(uuid,uuid,text,uuid,uuid) TO qisha_app;
RESET ROLE;
