-- S2-COMPLETE-BL-003: quarantine resolution/escalation (AC-109).
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
ALTER TABLE "import".quarantine_case
    ADD COLUMN requester_id uuid,
    ADD COLUMN competency_affecting boolean NOT NULL DEFAULT false;
CREATE TABLE "import".quarantine_decision (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    case_id uuid NOT NULL,
    decision text NOT NULL CHECK (decision IN
        ('accept_record', 'reject_all', 'escalated')),
    decided_by uuid NOT NULL,
    uploader_id uuid NOT NULL,
    requester_id uuid NOT NULL,
    accepted_record_id uuid,
    reason_ref text NOT NULL CHECK (reason_ref ~ '^[a-f0-9]{64}$'),
    decided_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, case_id)
        REFERENCES "import".quarantine_case,
    CHECK ((decision = 'accept_record')
           = (accepted_record_id IS NOT NULL)),
    CHECK (decision = 'escalated'
           OR (decided_by <> uploader_id
               AND decided_by <> requester_id))
);
ALTER TABLE "import".quarantine_decision ENABLE ROW LEVEL SECURITY;
ALTER TABLE "import".quarantine_decision FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON "import".quarantine_decision TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_read ON "import".quarantine_decision
    TO qisha_f05_03_owner USING (true);
GRANT SELECT, INSERT ON "import".quarantine_decision TO qisha_app;
GRANT UPDATE (state, decision, version)
    ON "import".quarantine_case TO qisha_app;
CREATE POLICY tenant_update ON "import".quarantine_case
    FOR UPDATE TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());

CREATE OR REPLACE FUNCTION "import".guard_quarantine_case()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = "import", pg_temp AS $$
BEGIN
    IF NEW.state = OLD.state AND NEW.decision IS NOT DISTINCT FROM
       OLD.decision THEN
        RETURN NEW;
    END IF;
    IF NOT ((OLD.state = 'open' AND NEW.state IN
                ('escalated', 'resolved'))
            OR (OLD.state = 'escalated' AND NEW.state = 'resolved'))
       OR NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'quarantine transition not permitted'
            USING ERRCODE = '42501';
    END IF;
    IF NEW.state = 'resolved' AND NOT EXISTS (
        SELECT 1 FROM "import".quarantine_decision d
         WHERE d.tenant_id = NEW.tenant_id
           AND d.case_id = NEW.id
           AND d.decision = NEW.decision) THEN
        RAISE EXCEPTION 'resolution requires decision record'
            USING ERRCODE = '42501';
    END IF;
    IF NEW.state = 'escalated' AND NOT EXISTS (
        SELECT 1 FROM "import".quarantine_decision d
         WHERE d.tenant_id = NEW.tenant_id
           AND d.case_id = NEW.id
           AND d.decision = 'escalated') THEN
        RAISE EXCEPTION 'escalation requires decision record'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_quarantine_case
    BEFORE UPDATE ON "import".quarantine_case
    FOR EACH ROW EXECUTE FUNCTION "import".guard_quarantine_case();
RESET ROLE;

CREATE UNIQUE INDEX quarantine_one_resolution
    ON "import".quarantine_decision (tenant_id, case_id)
    WHERE decision IN ('accept_record', 'reject_all');
CREATE OR REPLACE FUNCTION "import".guard_quarantine_decision()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = "import", pg_temp AS $$
DECLARE c "import".quarantine_case%ROWTYPE;
        b "import".import_batch%ROWTYPE;
BEGIN
    SELECT * INTO c FROM "import".quarantine_case
     WHERE tenant_id = NEW.tenant_id AND id = NEW.case_id;
    SELECT * INTO b FROM "import".import_batch
     WHERE tenant_id = NEW.tenant_id AND id = c.batch_id;
    IF NOT FOUND OR c.state = 'resolved'
       OR NEW.uploader_id IS DISTINCT FROM b.creator
       OR NEW.requester_id IS DISTINCT FROM c.requester_id
       OR (c.competency_affecting AND NEW.decision <>
           'escalated' AND c.state <> 'escalated')
       OR (NEW.decision = 'accept_record' AND NOT EXISTS (
           SELECT 1 FROM "import".quarantine_case_record q
            JOIN "import".source_record sr
              ON (sr.tenant_id, sr.batch_id, sr.row_locator)
               = (q.tenant_id, q.batch_id, q.row_locator)
            WHERE q.tenant_id = NEW.tenant_id
              AND q.case_id = NEW.case_id
              AND sr.id = NEW.accepted_record_id)) THEN
        RAISE EXCEPTION 'decision must match server case data'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_quarantine_decision
    BEFORE INSERT ON "import".quarantine_decision
    FOR EACH ROW EXECUTE FUNCTION "import".guard_quarantine_decision();

SET ROLE qisha_f05_03_owner;
CREATE OR REPLACE FUNCTION "import".quarantine_reenter()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = "import", measurement, pg_temp AS $$
DECLARE d "import".quarantine_decision%ROWTYPE;
BEGIN
    IF NEW.state = 'resolved' AND OLD.state <> 'resolved' THEN
        SELECT * INTO d FROM "import".quarantine_decision
         WHERE tenant_id = NEW.tenant_id AND case_id = NEW.id
           AND decision IN ('accept_record', 'reject_all');
        IF d.decision = 'accept_record' THEN
            INSERT INTO measurement.observation
                (tenant_id, batch_id, row_locator, status)
            SELECT q.tenant_id, q.batch_id, q.row_locator, 'accepted'
              FROM "import".quarantine_case_record q
              JOIN "import".source_record sr
                ON (sr.tenant_id, sr.batch_id, sr.row_locator)
                 = (q.tenant_id, q.batch_id, q.row_locator)
             WHERE q.tenant_id = NEW.tenant_id
               AND q.case_id = NEW.id
               AND sr.id = d.accepted_record_id
            ON CONFLICT (tenant_id, batch_id, row_locator)
            DO NOTHING;
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER quarantine_reenter
    AFTER UPDATE ON "import".quarantine_case
    FOR EACH ROW EXECUTE FUNCTION "import".quarantine_reenter();
RESET ROLE;
SET ROLE qisha_f05_03_owner;
CREATE POLICY owner_reenter ON measurement.observation
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
RESET ROLE;
SET ROLE qisha_f05_03_owner;
CREATE POLICY owner_read ON "import".quarantine_case_record
    TO qisha_f05_03_owner USING (true);
CREATE POLICY owner_read ON "import".source_record
    TO qisha_f05_03_owner USING (true);
RESET ROLE;
SET ROLE qisha_f05_03_owner;
DROP TRIGGER fence_observation ON measurement.observation;
CREATE CONSTRAINT TRIGGER fence_observation
    AFTER INSERT ON measurement.observation
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (session_user = 'qisha_worker')
    EXECUTE FUNCTION "import".fence();
RESET ROLE;
SET ROLE qisha_f05_03_owner;
GRANT USAGE ON SCHEMA measurement TO qisha_app;
GRANT SELECT ON measurement.observation TO qisha_app;
CREATE POLICY tenant_read ON measurement.observation
    FOR SELECT TO qisha_app
    USING (tenant_id = app.current_tenant());
RESET ROLE;
