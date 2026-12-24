-- Private S2-BL-008 storage. No application command or grant is enabled.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

CREATE TABLE decision.review_cycle (
    tenant_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    -- A later migration must bind any next cycle to authoritative correction evidence.
    cycle integer NOT NULL CHECK (cycle = 1),
    draft_sha256 text NOT NULL CHECK (draft_sha256 ~ '^[a-f0-9]{64}$'),
    evidence_link_id uuid,
    effective_version bigint NOT NULL CHECK (effective_version > 0),
    PRIMARY KEY (tenant_id, recommendation_id, cycle),
    FOREIGN KEY (tenant_id, recommendation_id) REFERENCES decision.recommendation,
    FOREIGN KEY (tenant_id, evidence_link_id) REFERENCES decision.recommendation_evidence (tenant_id, id)
);

CREATE TABLE decision.review_assignment (
    tenant_id uuid NOT NULL,
    recommendation_id text NOT NULL,
    cycle integer NOT NULL,
    sequence bigint NOT NULL CHECK (sequence > 0),
    reviewer_id uuid NOT NULL,
    assigned_by uuid NOT NULL CHECK (assigned_by <> reviewer_id),
    assigned_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, recommendation_id, cycle, sequence),
    UNIQUE (tenant_id, recommendation_id, cycle, sequence, reviewer_id),
    FOREIGN KEY (tenant_id, recommendation_id, cycle) REFERENCES decision.review_cycle
);

CREATE TABLE decision.escalation (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    cycle integer NOT NULL,
    reason_code text NOT NULL CHECK (reason_code IN
        ('reviewer_disagreement', 'limited_evidence_publication', 'no_eligible_reviewer')),
    raised_by uuid NOT NULL,
    raised_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, recommendation_id, cycle) REFERENCES decision.review_cycle
);

CREATE TABLE decision.review (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    recommendation_id text NOT NULL,
    review_cycle integer NOT NULL,
    assignment_sequence bigint NOT NULL,
    reviewer_id uuid NOT NULL,
    decision text NOT NULL CHECK (decision IN ('accept', 'modify', 'reject')),
    decided_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, recommendation_id, review_cycle),
    FOREIGN KEY (tenant_id, recommendation_id, review_cycle, assignment_sequence, reviewer_id)
        REFERENCES decision.review_assignment (tenant_id, recommendation_id, cycle, sequence, reviewer_id)
);

CREATE TABLE decision.review_reason (
    tenant_id uuid NOT NULL,
    review_id uuid NOT NULL,
    reason_code text NOT NULL CHECK (length(btrim(reason_code)) > 0),
    reason_note text CHECK (length(reason_note) <= 1000),
    modified_text_en text CHECK (length(btrim(modified_text_en)) > 0 AND length(modified_text_en) <= 2000),
    modified_text_ar text CHECK (length(btrim(modified_text_ar)) > 0 AND length(modified_text_ar) <= 2000),
    PRIMARY KEY (tenant_id, review_id),
    FOREIGN KEY (tenant_id, review_id) REFERENCES decision.review,
    CHECK ((modified_text_en IS NULL) = (modified_text_ar IS NULL))
);

-- A decision may use its opaque review ID as the reason reference. Its private
-- reason must be written in the same transaction.
ALTER TABLE decision.review ADD CONSTRAINT review_reason_required
    FOREIGN KEY (tenant_id, id) REFERENCES decision.review_reason (tenant_id, review_id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE FUNCTION decision.guard_review_history_insert() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    draft record;
    link_id uuid;
    snapshot decision.review_cycle%ROWTYPE;
    last_assignment bigint;
    cycle_number integer;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Review history requires read committed isolation' USING ERRCODE = '25000';
    END IF;
    -- Share C-04's serialization lock and check the evidence after obtaining it.
    SELECT r.state, r.draft_sha256, r.version, r.run_id, rule.drafter_id INTO draft
    FROM decision.recommendation r
    JOIN decision.recommendation_rule_version rule
        ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
    WHERE (r.tenant_id, r.id) = (NEW.tenant_id, NEW.recommendation_id)
    FOR UPDATE OF r;

    IF NOT FOUND OR draft.state NOT IN ('draft', 'pending_review') THEN
        RAISE EXCEPTION 'Review requires a reviewable draft' USING ERRCODE = '23514';
    END IF;
    PERFORM 1 FROM measure.calculation_run r
    WHERE (r.tenant_id, r.id) = (NEW.tenant_id, draft.run_id)
    FOR UPDATE;
    IF NOT FOUND OR EXISTS (
        SELECT 1 FROM measure.result_status_event s
        WHERE (s.tenant_id, s.run_id) = (NEW.tenant_id, draft.run_id)
    ) THEN
        RAISE EXCEPTION 'Review requires a current measurement run' USING ERRCODE = '23514';
    END IF;
    SELECT e.id INTO link_id FROM decision.recommendation_evidence e
    WHERE (e.tenant_id, e.recommendation_id) = (NEW.tenant_id, NEW.recommendation_id);

    IF TG_TABLE_NAME = 'review_cycle' THEN
        snapshot := NEW;
    ELSE
        IF TG_TABLE_NAME = 'review' THEN
            cycle_number := NEW.review_cycle;
        ELSE
            cycle_number := NEW.cycle;
        END IF;
        SELECT * INTO snapshot FROM decision.review_cycle c
        WHERE (c.tenant_id, c.recommendation_id, c.cycle) =
            (NEW.tenant_id, NEW.recommendation_id, cycle_number);
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Review requires a recorded cycle' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF (snapshot.draft_sha256, snapshot.effective_version, snapshot.evidence_link_id)
       IS DISTINCT FROM (draft.draft_sha256, draft.version + (link_id IS NOT NULL)::int, link_id) THEN
        RAISE EXCEPTION 'Review evidence snapshot is stale' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME IN ('review_assignment', 'review') THEN
        -- This only excludes the original drafter account. Activation requires
        -- an authoritative person and eligibility resolver for all parties.
        IF NEW.reviewer_id = draft.drafter_id THEN
            RAISE EXCEPTION 'The rule drafter cannot review the recommendation' USING ERRCODE = '23514';
        END IF;
        IF EXISTS (
            SELECT 1 FROM decision.review r WHERE (r.tenant_id, r.recommendation_id, r.review_cycle) =
                (NEW.tenant_id, NEW.recommendation_id, cycle_number)
        ) THEN
            RAISE EXCEPTION 'Review cycle is decided' USING ERRCODE = '23514';
        END IF;
        SELECT coalesce(max(a.sequence), 0) INTO last_assignment
        FROM decision.review_assignment a WHERE (a.tenant_id, a.recommendation_id, a.cycle) =
            (NEW.tenant_id, NEW.recommendation_id, cycle_number);
        IF TG_TABLE_NAME = 'review_assignment' THEN
            IF NEW.sequence <> last_assignment + 1 THEN
                RAISE EXCEPTION 'Assignment sequence must advance by one' USING ERRCODE = '23514';
            END IF;
        ELSIF NEW.assignment_sequence <> last_assignment THEN
            RAISE EXCEPTION 'Review requires the current assignment' USING ERRCODE = '23514';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION decision.guard_review_reason_insert() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM decision.review r
        WHERE (r.tenant_id, r.id) = (NEW.tenant_id, NEW.review_id)
          AND (r.decision = 'modify') = (NEW.modified_text_en IS NOT NULL)
    ) THEN
        RAISE EXCEPTION 'Review reason must match the recorded decision' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;

DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'decision.review_cycle'::regclass, 'decision.review_assignment'::regclass,
        'decision.escalation'::regclass, 'decision.review'::regclass, 'decision.review_reason'::regclass
    ] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY owner_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())',
            relation);
        EXECUTE format('REVOKE ALL ON TABLE %s FROM PUBLIC, qisha_app', relation);
        EXECUTE format('CREATE TRIGGER review_history_immutable BEFORE UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION decision.reject_recommendation_history_change()', relation);
        IF relation <> 'decision.review_reason'::regclass THEN
            EXECUTE format('CREATE TRIGGER review_history_guard BEFORE INSERT ON %s
                FOR EACH ROW EXECUTE FUNCTION decision.guard_review_history_insert()', relation);
        END IF;
    END LOOP;
END $$;

CREATE TRIGGER review_reason_guard BEFORE INSERT ON decision.review_reason
    FOR EACH ROW EXECUTE FUNCTION decision.guard_review_reason_insert();

REVOKE ALL ON FUNCTION decision.guard_review_history_insert(),
    decision.guard_review_reason_insert() FROM PUBLIC, qisha_app;
RESET ROLE;
