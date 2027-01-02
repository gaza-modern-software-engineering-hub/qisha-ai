-- Disposable L2 only. Requires F05-03 and the definitions profile.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
CREATE SCHEMA "import" AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
CREATE TABLE defs.import_template_version (
    tenant_id uuid REFERENCES core.tenant(id),
    id uuid,
    code text NOT NULL,
    content jsonb NOT NULL,
    digest text NOT NULL CHECK (digest ~ '^[a-f0-9]{64}$$'),
    status text NOT NULL CHECK (status IN ('draft','approved','retired')),
    PRIMARY KEY (tenant_id,id)
);
CREATE TABLE "import".import_batch (
    tenant_id uuid,
    id uuid,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    template_id uuid NOT NULL,
    template_digest text NOT NULL,
    creator uuid NOT NULL,
    replay_key text NOT NULL,
    request_digest text NOT NULL,
    state text NOT NULL DEFAULT 'awaiting_upload' CHECK (state IN
        ('awaiting_upload','staged','rejected','validating','validated','commit_pending',
         'committed','commit_failed','validation_failed','expired','discarded')),
    version bigint NOT NULL DEFAULT 1,
    source_sha256 text CHECK (source_sha256 ~ '^[a-f0-9]{64}$$'),
    job_id uuid,
    requested_by uuid,
    requested_session uuid,
    validation jsonb,
    FOREIGN KEY (tenant_id,job_id) REFERENCES core.job,
    rejection jsonb,
    reimport_of uuid,
    FOREIGN KEY (tenant_id,reimport_of) REFERENCES "import".import_batch(tenant_id,id),
    rows_read integer,
    trailing_blanks integer,
    destination jsonb,
    destination_digest text CHECK (destination_digest ~ '^[a-f0-9]{64}$'),
    CHECK ((destination IS NULL) = (destination_digest IS NULL)),
    PRIMARY KEY (tenant_id,id),
    UNIQUE (tenant_id,creator,replay_key),
    FOREIGN KEY (tenant_id,program_id,cohort_id) REFERENCES core.cohort(tenant_id,program_id,id),
    FOREIGN KEY (tenant_id,template_id) REFERENCES defs.import_template_version(tenant_id,id)
);
CREATE TABLE "import".source_record (
    tenant_id uuid, batch_id uuid, row_locator integer CHECK (row_locator > 0),
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    cells jsonb NOT NULL CHECK (jsonb_typeof(cells)='object'),
    PRIMARY KEY (tenant_id,batch_id,row_locator),
    FOREIGN KEY (tenant_id,batch_id) REFERENCES "import".import_batch
);
CREATE TABLE "import".row_diagnostic (
    tenant_id uuid, batch_id uuid, row_locator integer,
    reason_code text NOT NULL CHECK (reason_code ~ '^(IMP|EX)-[A-Z0-9-]+$$'),
    PRIMARY KEY (tenant_id,batch_id,row_locator,reason_code),
    FOREIGN KEY (tenant_id,batch_id,row_locator) REFERENCES "import".source_record
);
CREATE TABLE "import".record_status_event (
    tenant_id uuid, batch_id uuid, row_locator integer, version bigint,
    status text NOT NULL CHECK (status IN
        ('accepted','rejected','quarantined_conflict','missing_incomplete','corrected')),
    PRIMARY KEY (tenant_id,batch_id,row_locator,version),
    FOREIGN KEY (tenant_id,batch_id,row_locator) REFERENCES "import".source_record
);
DO $$
DECLARE rel regclass;
BEGIN
    FOREACH rel IN ARRAY ARRAY['defs.import_template_version'::regclass,
        '"import".import_batch'::regclass, '"import".source_record'::regclass,
        '"import".row_diagnostic'::regclass, '"import".record_status_event'::regclass]
    LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY',rel);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY',rel);
        EXECUTE format('CREATE POLICY tenant ON %s TO qisha_app USING
            (tenant_id=app.current_tenant()) WITH CHECK (tenant_id=app.current_tenant())',rel);
        EXECUTE format('GRANT SELECT ON %s TO qisha_app',rel);
    END LOOP;
END $$;
GRANT USAGE ON SCHEMA "import" TO qisha_app;
CREATE FUNCTION app.import_actor() RETURNS uuid LANGUAGE sql SECURITY DEFINER
SET search_path=pg_catalog AS $$
    SELECT user_id FROM app.lock_int001_session(current_setting('qisha.import_session_proof', true))
    WHERE active_role='MEOfficer'

$$;
REVOKE ALL ON FUNCTION app.import_actor() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.import_actor() TO qisha_app;
CREATE FUNCTION app.import_scope_allowed(program uuid, cohort uuid, needs_step_up boolean)
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT EXISTS (
        SELECT FROM app.lock_int001_session(current_setting('qisha.import_session_proof', true)) s
        JOIN app.int001_staff_assignments(current_setting('qisha.import_session_proof', true)) a
          USING (tenant_id,user_id)
        WHERE s.active_role='MEOfficer' AND s.group_id IS NULL
          AND (s.program_id IS NULL OR s.program_id=program)
          AND (s.cohort_id IS NULL OR s.cohort_id=cohort)
          AND a.program_id=program AND a.cohort_id=cohort AND a.group_id IS NULL
          AND a.duty='me' AND (NOT needs_step_up OR s.fresh_step_up)
    )
$$;
REVOKE ALL ON FUNCTION app.import_scope_allowed(uuid,uuid,boolean) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.import_scope_allowed(uuid,uuid,boolean) TO qisha_app;
CREATE POLICY creator_insert ON "import".import_batch AS RESTRICTIVE FOR INSERT TO qisha_app
    WITH CHECK (creator=app.import_actor() AND app.import_scope_allowed(program_id,cohort_id,false) AND state='awaiting_upload');
CREATE POLICY creator_stage ON "import".import_batch AS RESTRICTIVE FOR UPDATE TO qisha_app
    USING (creator=app.import_actor() AND state IN ('awaiting_upload','staged','validating','validated','commit_failed','validation_failed'))
    WITH CHECK (creator=app.import_actor() AND app.import_scope_allowed(program_id,cohort_id,state='commit_pending') AND (
                (state IN ('validating','commit_pending') AND job_id IS NOT NULL) OR
                state='discarded' OR (version=2 AND (
                (state='rejected' AND rejection IS NOT NULL) OR
                (state='discarded' AND reimport_of IS NOT NULL) OR
                (state='staged'
                AND source_sha256 IS NOT NULL AND rows_read IS NOT NULL
                AND trailing_blanks IS NOT NULL AND rows_read>=trailing_blanks AND trailing_blanks>=0)))));
CREATE POLICY creator_row ON "import".source_record AS RESTRICTIVE FOR INSERT TO qisha_app
    WITH CHECK (EXISTS (SELECT FROM "import".import_batch b
        WHERE b.tenant_id=source_record.tenant_id AND b.id=source_record.batch_id
        AND b.creator=app.import_actor() AND app.import_scope_allowed(b.program_id,b.cohort_id,false) AND b.state='awaiting_upload'));
CREATE FUNCTION defs.serialize_import_template() RETURNS trigger LANGUAGE plpgsql
SET search_path=pg_catalog AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended(OLD.tenant_id::text,4));
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    IF OLD.status='approved' AND (NEW.content,NEW.digest,NEW.id,NEW.tenant_id,NEW.code)
        IS DISTINCT FROM (OLD.content,OLD.digest,OLD.id,OLD.tenant_id,OLD.code) THEN
        RAISE EXCEPTION 'Approved template is immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER template_serial BEFORE UPDATE OR DELETE ON defs.import_template_version
    FOR EACH ROW EXECUTE FUNCTION defs.serialize_import_template();
GRANT INSERT (tenant_id,id,program_id,cohort_id,template_id,template_digest,creator,replay_key,request_digest,destination,destination_digest)
    ON "import".import_batch TO qisha_app;
GRANT INSERT ON "import".source_record TO qisha_app;
GRANT UPDATE (state,version,job_id,requested_by,rejection,reimport_of,source_sha256,rows_read,trailing_blanks) ON "import".import_batch TO qisha_app;
RESET ROLE;
SET ROLE qisha_f05_03_owner;
CREATE TABLE "import".command (
    tenant_id uuid, actor uuid, token text, digest text NOT NULL,
    batch_id uuid NOT NULL, job_id uuid,
    PRIMARY KEY (tenant_id,actor,token),
    FOREIGN KEY (tenant_id,batch_id) REFERENCES "import".import_batch,
    FOREIGN KEY (tenant_id,job_id) REFERENCES core.job
);
ALTER TABLE "import".command ENABLE ROW LEVEL SECURITY;
ALTER TABLE "import".command FORCE ROW LEVEL SECURITY;
CREATE POLICY own_command ON "import".command TO qisha_app
    USING (tenant_id=app.current_tenant() AND actor=app.import_actor());
GRANT SELECT,INSERT ON "import".command TO qisha_app;
CREATE POLICY enqueue_import ON core.job FOR INSERT TO qisha_app
    WITH CHECK (tenant_id=app.current_tenant() AND app.import_actor() IS NOT NULL AND state='ready');
GRANT INSERT (tenant_id,id,cohort_id) ON core.job TO qisha_app;
GRANT USAGE ON SCHEMA "import" TO qisha_worker;
GRANT SELECT ON "import".import_batch,"import".source_record TO qisha_worker;
GRANT UPDATE (state,version,validation) ON "import".import_batch TO qisha_worker;
GRANT INSERT ON "import".record_status_event,"import".row_diagnostic TO qisha_worker;
GRANT SELECT,DELETE ON "import".row_diagnostic TO qisha_worker;
CREATE POLICY leased_batch ON "import".import_batch TO qisha_worker USING (
    (tenant_id,job_id,cohort_id) IN (SELECT * FROM app.current_worker_target())
);
CREATE POLICY leased_rows ON "import".source_record FOR SELECT TO qisha_worker USING (
    (tenant_id,batch_id) IN (SELECT tenant_id,id FROM "import".import_batch)
);
CREATE POLICY leased_events ON "import".record_status_event FOR INSERT TO qisha_worker WITH CHECK (
    (tenant_id,batch_id) IN (SELECT tenant_id,id FROM "import".import_batch WHERE state='commit_pending')
);
CREATE POLICY leased_diagnostics ON "import".row_diagnostic FOR INSERT TO qisha_worker WITH CHECK (
    (tenant_id,batch_id) IN (SELECT tenant_id,id FROM "import".import_batch WHERE state='validating')
);
CREATE POLICY leased_diagnostics_read ON "import".row_diagnostic FOR SELECT TO qisha_worker USING (
    (tenant_id,batch_id) IN (SELECT tenant_id,id FROM "import".import_batch)
);
CREATE POLICY leased_diagnostics_delete ON "import".row_diagnostic FOR DELETE TO qisha_worker USING (
    (tenant_id,batch_id) IN (SELECT tenant_id,id FROM "import".import_batch WHERE state='validating')
);
CREATE POLICY worker_authority_batch ON "import".import_batch FOR SELECT TO qisha_f05_03_owner
    USING ((tenant_id,job_id,cohort_id) IN (SELECT * FROM app.current_worker_target()));
CREATE FUNCTION app.import_worker_authorized(batch uuid) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE target record;
BEGIN
    SELECT b.tenant_id,b.requested_by,b.requested_session,b.program_id,b.cohort_id,b.state
      INTO target FROM "import".import_batch b WHERE b.id=batch;
    IF NOT FOUND OR current_setting('transaction_isolation') <> 'read committed' THEN
        RETURN false;
    END IF;
    PERFORM 1 FROM int001_private.authority_fence f WHERE f.tenant_id=target.tenant_id FOR SHARE;
    IF NOT FOUND THEN RETURN false; END IF;
    RETURN EXISTS (
        SELECT FROM core.session s
        JOIN core.user_account u USING (tenant_id)
        JOIN gov.role_assignment r ON (r.tenant_id,r.id,r.user_id)=(s.tenant_id,s.role_assignment_id,s.user_id)
        JOIN core.staff_assignment a ON (a.tenant_id,a.user_id)=(s.tenant_id,s.user_id)
        WHERE (s.tenant_id,s.id,s.user_id)=(target.tenant_id,target.requested_session,target.requested_by)
          AND u.id=s.user_id AND u.active AND u.auth_epoch=s.auth_epoch
          AND s.revoked_at IS NULL AND s.idle_expires_at>clock_timestamp()
          AND s.absolute_expires_at>clock_timestamp()
          AND (target.state NOT IN ('commit_pending','committed')
               OR s.step_up_expires_at>clock_timestamp())
          AND r.role='MEOfficer' AND r.revoked_at IS NULL AND r.validity @> clock_timestamp()
          AND r.group_id IS NULL AND (r.program_id IS NULL OR r.program_id=target.program_id)
          AND (r.cohort_id IS NULL OR r.cohort_id=target.cohort_id)
          AND a.program_id=target.program_id AND a.cohort_id=target.cohort_id AND a.group_id IS NULL
          AND a.duty='me' AND a.revoked_at IS NULL AND a.validity @> clock_timestamp()
    );
END $$;
REVOKE ALL ON FUNCTION app.import_worker_authorized(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.import_worker_authorized(uuid) TO qisha_worker;
CREATE FUNCTION "import".guard_change() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
    IF NEW.version<>OLD.version+1 OR NOT (
        (session_user='qisha_app' AND (
            (OLD.state='awaiting_upload' AND NEW.state IN ('staged','rejected')) OR
            (OLD.state IN ('awaiting_upload','staged','validating','validated','commit_failed','validation_failed')
                AND NEW.state='discarded') OR
            (OLD.state IN ('staged','validated','commit_failed','validation_failed') AND NEW.state='validating') OR
            (OLD.state='validated' AND NEW.state='commit_pending')))
        OR (session_user='qisha_worker' AND (
            (OLD.state='validating' AND NEW.state IN ('validated','validation_failed')) OR
            (OLD.state='commit_pending' AND NEW.state IN ('committed','commit_failed'))))
    ) THEN RAISE EXCEPTION 'Invalid import transition' USING ERRCODE='42501'; END IF;
    IF session_user='qisha_app' AND NEW.state IN ('validating','commit_pending') THEN
        SELECT session_id INTO NEW.requested_session
        FROM app.lock_int001_session(current_setting('qisha.import_session_proof', true))
        WHERE user_id=NEW.requested_by AND active_role='MEOfficer';
        IF NEW.requested_session IS NULL THEN
            RAISE EXCEPTION 'Import authority unavailable' USING ERRCODE='42501';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER batch_transition BEFORE UPDATE ON "import".import_batch
    FOR EACH ROW EXECUTE FUNCTION "import".guard_change();
CREATE FUNCTION "import".fence() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE j core.job := f05_03_private.bound_job();
BEGIN
    IF (current_query() COLLATE "C") !~* '^[[:space:]]*COMMIT[[:space:]]*;?[[:space:]]*$'
        OR j.state IS DISTINCT FROM 'succeeded' OR j.completed_xid IS DISTINCT FROM pg_current_xact_id()
        OR j.tenant_id IS DISTINCT FROM COALESCE(NEW.tenant_id, OLD.tenant_id) THEN
        RAISE EXCEPTION 'Import lease lost' USING ERRCODE='42501';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER fence_batch AFTER UPDATE ON "import".import_batch
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (session_user='qisha_worker')
    EXECUTE FUNCTION "import".fence();
CREATE CONSTRAINT TRIGGER fence_status AFTER INSERT ON "import".record_status_event
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION "import".fence();
CREATE CONSTRAINT TRIGGER fence_diagnostic AFTER INSERT ON "import".row_diagnostic
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION "import".fence();
CREATE CONSTRAINT TRIGGER fence_diagnostic_delete AFTER DELETE ON "import".row_diagnostic
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION "import".fence();
RESET ROLE;
SET ROLE qisha_f05_03_owner;
CREATE FUNCTION app.import_job_state(j uuid) RETURNS text LANGUAGE sql SECURITY DEFINER
SET search_path=pg_catalog AS $$
    SELECT state FROM core.job WHERE tenant_id=app.current_tenant() AND id=j
$$;
REVOKE ALL ON FUNCTION app.import_job_state(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.import_job_state(uuid) TO qisha_app;
RESET ROLE;
CREATE SCHEMA measurement AUTHORIZATION qisha_f05_03_owner;
SET ROLE qisha_f05_03_owner;
GRANT USAGE ON SCHEMA measurement,audit TO qisha_worker;
ALTER TABLE audit.audit_event ADD COLUMN prev_hash text CHECK (prev_hash ~ '^[a-f0-9]{64}$');
ALTER TABLE audit.audit_event ADD COLUMN event_hash text CHECK (event_hash ~ '^[a-f0-9]{64}$');
ALTER TABLE audit.audit_event ADD COLUMN chain_seq bigint GENERATED ALWAYS AS IDENTITY;
CREATE INDEX audit_event_chain_idx ON audit.audit_event (tenant_id, chain_seq DESC);
GRANT INSERT ON audit.audit_event TO qisha_worker;
CREATE FUNCTION app.import_audit_head() RETURNS text LANGUAGE sql SECURITY DEFINER
SET search_path=pg_catalog AS $$
    SELECT event_hash FROM audit.audit_event
    WHERE tenant_id IN (SELECT tenant_id FROM app.current_worker_target())
      AND event_hash IS NOT NULL ORDER BY chain_seq DESC LIMIT 1
$$;
REVOKE ALL ON FUNCTION app.import_audit_head() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.import_audit_head() TO qisha_worker;
CREATE TABLE "import".justification (
    tenant_id uuid, id uuid, audit_ref text NOT NULL, batch_id uuid NOT NULL, actor_id uuid NOT NULL,
    note text NOT NULL CHECK (char_length(note) BETWEEN 1 AND 1000),
    PRIMARY KEY (tenant_id,id),
    FOREIGN KEY (tenant_id,audit_ref) REFERENCES audit.audit_event(tenant_id,id),
    FOREIGN KEY (tenant_id,batch_id) REFERENCES "import".import_batch
);
ALTER TABLE "import".justification ENABLE ROW LEVEL SECURITY;
ALTER TABLE "import".justification FORCE ROW LEVEL SECURITY;
GRANT INSERT ON "import".justification TO qisha_app;
CREATE POLICY import_justification_insert ON "import".justification FOR INSERT TO qisha_app WITH CHECK (
    actor_id=app.import_actor() AND EXISTS (
        SELECT FROM audit.audit_event e WHERE e.tenant_id=justification.tenant_id
        AND e.id=justification.audit_ref AND e.justification_ref=justification.id
        AND e.resource_id=justification.batch_id::text AND e.actor_id=justification.actor_id::text
        AND e.event_type IN ('import.discarded','import.commit_requested')
    )
);
CREATE POLICY import_request_audit ON audit.audit_event FOR INSERT TO qisha_app WITH CHECK (
    tenant_id=app.current_tenant() AND actor_id=app.import_actor()::text
    AND resource_type='R10' AND actor_role='MEOfficer'
    AND event_hash IS NOT NULL AND prev_hash IS NOT NULL
    AND (justification_ref IS NULL OR event_type IN ('import.discarded','import.commit_requested'))
    AND (reason_code IS NULL OR event_type='import.denied'
         OR (event_type='import.discarded' AND reason_code='import_cancelled_by_request')
         OR (event_type='import.commit_requested' AND reason_code='import_confirmation_recorded'))
    AND ((event_type='import.denied' AND outcome='denied')
         OR (event_type IN ('import.batch_created','import.staged','import.rejected',
                            'import.reimport_identical','import.discarded',
                            'import.validation_started','import.commit_requested')
             AND outcome='succeeded'
             AND EXISTS (SELECT FROM "import".import_batch b WHERE b.tenant_id=audit_event.tenant_id
                         AND b.id::text=audit_event.resource_id AND b.creator=app.import_actor())))
);
CREATE POLICY import_audit ON audit.audit_event FOR INSERT TO qisha_worker WITH CHECK (
    resource_type='R10' AND event_type IN ('import.validated','import.committed','import.commit_failed','import.validation_failed')
    AND (tenant_id,resource_id) IN (SELECT tenant_id,id::text FROM "import".import_batch)
);
CREATE CONSTRAINT TRIGGER fence_import_audit AFTER INSERT ON audit.audit_event
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN (session_user='qisha_worker')
    EXECUTE FUNCTION "import".fence();
CREATE TABLE measurement.observation (
    tenant_id uuid, batch_id uuid, row_locator integer,
    status text NOT NULL CHECK (status IN ('accepted','missing_incomplete')),
    PRIMARY KEY (tenant_id,batch_id,row_locator),
    FOREIGN KEY (tenant_id,batch_id,row_locator) REFERENCES "import".source_record
);
ALTER TABLE measurement.observation ENABLE ROW LEVEL SECURITY;
ALTER TABLE measurement.observation FORCE ROW LEVEL SECURITY;
GRANT INSERT ON measurement.observation TO qisha_worker;
CREATE POLICY ingest ON measurement.observation FOR INSERT TO qisha_worker WITH CHECK (
    EXISTS (SELECT FROM "import".import_batch b WHERE b.tenant_id=observation.tenant_id
            AND b.id=observation.batch_id AND b.state='committed'
            AND b.validation->'result'->'fates'->>(observation.row_locator-1)=observation.status)
);
CREATE CONSTRAINT TRIGGER fence_observation AFTER INSERT ON measurement.observation
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION "import".fence();
RESET ROLE;
SET ROLE qisha_f05_03_owner;
CREATE FUNCTION "import".cancel_validation() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path=pg_catalog AS $$
BEGIN
    IF OLD.state='validating' AND NEW.state='discarded' THEN
        UPDATE core.job SET state='cancelled', lease_owner=NULL, lease_digest=NULL, lease_expires_at=NULL
        WHERE tenant_id=OLD.tenant_id AND id=OLD.job_id AND cohort_id=OLD.cohort_id
          AND state IN ('ready','leased');
        IF NOT FOUND THEN RAISE EXCEPTION 'Validation no longer active'; END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER cancel_validation AFTER UPDATE ON "import".import_batch
    FOR EACH ROW EXECUTE FUNCTION "import".cancel_validation();
RESET ROLE;
