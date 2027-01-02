-- Durable C-06 publication for the guarded disposable profile.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

-- Disposition of existing history. Nothing is backfilled, because no source
-- can prove an identity, evidence binding or audit that was never recorded.
--   A decision.review written before this migration has no publication. It stays
--   immutable history, its cycle stays decided, and C-11 cannot use it. A later
--   guarded review cycle is the only way to a usable decision.
--   A recommendation whose rule drafter has no account cannot pass C-06, which
--   must exclude the drafter as a person. It stays open until the institution
--   provides a real account and an approved identity binding for that drafter.
-- List both kinds with infra/local/preflight_s2_bl_010_upgrade.sql before and
-- after the upgrade.
CREATE TABLE decision.review_publication (
    tenant_id uuid NOT NULL,
    review_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    review_cycle integer NOT NULL,
    reviewer_id uuid NOT NULL,
    person_id uuid NOT NULL,
    binding_id uuid NOT NULL,
    draft_sha256 text NOT NULL CHECK (draft_sha256 ~ '^[a-f0-9]{64}$'),
    effective_version bigint NOT NULL CHECK (effective_version > 0),
    evidence_link_id uuid,
    evidence_sha256 text NOT NULL CHECK (evidence_sha256 ~ '^[a-f0-9]{64}$'),
    run_id uuid NOT NULL,
    audit_event_id text NOT NULL,
    PRIMARY KEY (tenant_id, review_id),
    UNIQUE (tenant_id, recommendation_id, review_cycle),
    UNIQUE (tenant_id, audit_event_id),
    FOREIGN KEY (tenant_id, review_id) REFERENCES decision.review,
    FOREIGN KEY (tenant_id, recommendation_id, review_cycle) REFERENCES decision.review_cycle,
    FOREIGN KEY (tenant_id, binding_id, reviewer_id, person_id)
        REFERENCES int001_private.identity_staff_binding_event (tenant_id, id, account_id, person_id),
    FOREIGN KEY (tenant_id, evidence_link_id) REFERENCES decision.recommendation_evidence (tenant_id, id),
    FOREIGN KEY (tenant_id, run_id) REFERENCES measure.calculation_run,
    FOREIGN KEY (tenant_id, audit_event_id) REFERENCES audit.audit_event (tenant_id, id)
);

ALTER TABLE decision.review_publication ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.review_publication FORCE ROW LEVEL SECURITY;
CREATE POLICY owner_scope ON decision.review_publication TO qisha_f05_03_owner
    USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant());

CREATE FUNCTION decision.guard_review_publication() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Review publication requires read committed isolation' USING ERRCODE = '25000';
    END IF;
    PERFORM 1 FROM int001_private.authority_fence f
    WHERE f.tenant_id = NEW.tenant_id AND f.tenant_id = app.current_tenant()
    FOR SHARE;
    IF NOT FOUND OR NOT EXISTS (
        SELECT 1 FROM int001_private.identity_staff_binding_event e
        WHERE (e.tenant_id, e.account_id, e.id, e.person_id)
              = (NEW.tenant_id, NEW.reviewer_id, NEW.binding_id, NEW.person_id)
          AND e.operation <> 'revoke'
          AND NOT EXISTS (
              SELECT 1 FROM int001_private.identity_staff_binding_event later
              WHERE (later.tenant_id, later.account_id) = (e.tenant_id, e.account_id)
                AND later.revision > e.revision
          )
    ) THEN
        RAISE EXCEPTION 'Review publication requires the current verified identity' USING ERRCODE = '23514';
    END IF;
    PERFORM 1 FROM decision.recommendation r
    WHERE (r.tenant_id, r.id, r.run_id) = (NEW.tenant_id, NEW.recommendation_id, NEW.run_id)
      AND r.state IN ('draft', 'pending_review')
    FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Review publication requires a reviewable recommendation' USING ERRCODE = '23514';
    END IF;
    PERFORM 1 FROM measure.calculation_run r
    WHERE (r.tenant_id, r.id) = (NEW.tenant_id, NEW.run_id)
    FOR UPDATE;
    IF NOT FOUND OR EXISTS (
        SELECT 1 FROM measure.result_status_event s WHERE (s.tenant_id, s.run_id) = (NEW.tenant_id, NEW.run_id)
    ) THEN
        RAISE EXCEPTION 'Review publication requires a current calculation run' USING ERRCODE = '23514';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM decision.review r
        JOIN decision.review_cycle c ON (r.tenant_id, r.recommendation_id, r.review_cycle)
                                      = (c.tenant_id, c.recommendation_id, c.cycle)
        WHERE (r.tenant_id, r.id, r.recommendation_id, r.review_cycle, r.reviewer_id)
            = (NEW.tenant_id, NEW.review_id, NEW.recommendation_id, NEW.review_cycle, NEW.reviewer_id)
          AND (c.draft_sha256, c.effective_version, c.evidence_link_id)
                IS NOT DISTINCT FROM (NEW.draft_sha256, NEW.effective_version, NEW.evidence_link_id)
          AND NOT EXISTS (
              SELECT 1 FROM decision.review_cycle later
              WHERE (later.tenant_id, later.recommendation_id) = (c.tenant_id, c.recommendation_id)
                AND later.cycle > c.cycle
          )
    ) OR NOT EXISTS (
        SELECT 1 FROM audit.audit_event a
        WHERE (a.tenant_id, a.id, a.event_type, a.actor_id, a.resource_type, a.resource_id,
               a.action, a.outcome, a.reference, a.justification_ref, a.coi_result)
            = (NEW.tenant_id, NEW.audit_event_id, 'review.decided', NEW.reviewer_id::text, 'R17',
               NEW.recommendation_id, 'A', 'succeeded', NEW.review_id::text, NEW.review_id, 'clear')
          AND a.versions[1:3] = ARRAY[NEW.draft_sha256, NEW.effective_version::text, NEW.review_cycle::text]
    ) THEN
        RAISE EXCEPTION 'Review publication requires the exact review snapshot and audit' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER review_publication_guard BEFORE INSERT ON decision.review_publication
    FOR EACH ROW EXECUTE FUNCTION decision.guard_review_publication();
CREATE TRIGGER review_publication_immutable BEFORE UPDATE OR DELETE ON decision.review_publication
    FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change();
REVOKE ALL ON TABLE decision.review_publication FROM PUBLIC, qisha_app;
REVOKE ALL ON FUNCTION decision.guard_review_publication() FROM PUBLIC, qisha_app;
RESET ROLE;
