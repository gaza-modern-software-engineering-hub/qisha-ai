-- S2-BL-009 corrective actions. Disposable instances only.
DO $$
BEGIN
    IF current_setting('cluster_name', true)
            IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;
CREATE TABLE decision.corrective_action (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    cohort_id uuid NOT NULL,
    review_id uuid NOT NULL,
    review_decision text NOT NULL
        CHECK (review_decision IN ('accept', 'modify')),
    owner_id uuid NOT NULL,
    due_date date NOT NULL,
    metric_code text NOT NULL
        CHECK (metric_code IN ('improvement', 'gap', 'coverage')),
    instrument_version text NOT NULL,
    skill_version text NOT NULL,
    target_version text NOT NULL,
    follow_up_start date NOT NULL,
    follow_up_end date NOT NULL CHECK (follow_up_end >= follow_up_start),
    state text NOT NULL DEFAULT 'open'
        CHECK (state IN ('open', 'in_progress', 'done')),
    archived boolean NOT NULL DEFAULT false,
    version integer NOT NULL DEFAULT 1 CHECK (version >= 1),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, review_id)
        REFERENCES decision.review (tenant_id, id)
);
ALTER TABLE decision.corrective_action ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision.corrective_action FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant ON decision.corrective_action TO qisha_app
    USING (tenant_id = app.current_tenant())
    WITH CHECK (tenant_id = app.current_tenant());
CREATE POLICY owner_all ON decision.corrective_action
    TO qisha_f05_03_owner USING (true) WITH CHECK (true);
GRANT SELECT, INSERT ON decision.corrective_action TO qisha_app;
GRANT UPDATE (state, owner_id, due_date, archived, version)
    ON decision.corrective_action TO qisha_app;

CREATE OR REPLACE FUNCTION decision.guard_action_insert()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
BEGIN
    IF NEW.state <> 'open' OR NEW.archived OR NEW.version <> 1 THEN
        RAISE EXCEPTION 'action must start open'
            USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM decision.review r
         WHERE r.tenant_id = NEW.tenant_id AND r.id = NEW.review_id
           AND r.decision = NEW.review_decision
           AND r.decision IN ('accept', 'modify')) THEN
        RAISE EXCEPTION 'action requires accept/modify review'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_action_insert
    BEFORE INSERT ON decision.corrective_action
    FOR EACH ROW EXECUTE FUNCTION decision.guard_action_insert();

CREATE OR REPLACE FUNCTION decision.guard_action_update()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
BEGIN
    IF NEW.version <> OLD.version + 1 THEN
        RAISE EXCEPTION 'version must increment by one'
            USING ERRCODE = '42501';
    END IF;
    IF OLD.archived THEN
        RAISE EXCEPTION 'archived action is immutable'
            USING ERRCODE = '42501';
    END IF;
    IF NEW.state <> OLD.state AND NOT (
            (OLD.state = 'open' AND NEW.state = 'in_progress')
            OR (OLD.state = 'in_progress' AND NEW.state = 'done'))
    THEN
        RAISE EXCEPTION 'invalid state transition'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER guard_action_update
    BEFORE UPDATE ON decision.corrective_action
    FOR EACH ROW EXECUTE FUNCTION decision.guard_action_update();
RESET ROLE;
SET ROLE qisha_f05_03_owner;
CREATE OR REPLACE FUNCTION decision.guard_action_insert()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = decision, pg_temp AS $$
BEGIN
    IF NEW.state <> 'open' OR NEW.archived OR NEW.version <> 1 THEN
        RAISE EXCEPTION 'action must start open'
            USING ERRCODE = '42501';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM decision.review r
        JOIN decision.recommendation rec
          ON rec.tenant_id = r.tenant_id
         AND rec.id = r.recommendation_id
         WHERE r.tenant_id = NEW.tenant_id AND r.id = NEW.review_id
           AND r.decision = NEW.review_decision
           AND r.decision IN ('accept', 'modify')
           AND r.review_cycle = rec.review_cycle
           AND rec.cohort_id = NEW.cohort_id::text
           AND ((r.decision = 'accept' AND rec.state = 'accepted')
                OR (r.decision = 'modify'
                    AND rec.state = 'modified'))) THEN
        RAISE EXCEPTION 'action requires current accept/modify'
            USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END $$;
RESET ROLE;
