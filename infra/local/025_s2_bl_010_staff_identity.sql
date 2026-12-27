-- Institutional staff identity registry for the guarded F05-03 profile.
-- No institution, account, or maintainer authority is seeded by this migration.
DO $$
BEGIN
    IF current_database() <> 'qisha_f05_03_test'
       OR current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Disposable instance required';
    END IF;
END $$;

SET ROLE qisha_f05_03_owner;

CREATE TABLE int001_private.identity_staff_person (
    tenant_id uuid NOT NULL REFERENCES core.tenant(id),
    -- Unique within the tenant only: a global key would let one tenant block, and
    -- so detect, an identifier that another tenant uses.
    id uuid NOT NULL,
    PRIMARY KEY (tenant_id, id)
);

-- This dedicated capability is filed from attributable institutional evidence
-- by the controlled deployment operator. Ordinary application roles confer
-- no maintenance authority. The institution verifies account and person
-- attribution independently of the bindings this capability can administer.
CREATE TABLE int001_private.identity_staff_maintainer (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    account_id uuid NOT NULL,
    person_id uuid NOT NULL,
    validity tstzrange NOT NULL CHECK (NOT isempty(validity)
        AND isfinite(lower(validity)) IS TRUE AND isfinite(upper(validity)) IS TRUE),
    authorization_sha256 bytea NOT NULL CHECK (octet_length(authorization_sha256) = 32),
    authorization_audit_id text NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, account_id) REFERENCES core.user_account(tenant_id, id),
    FOREIGN KEY (tenant_id, authorization_audit_id) REFERENCES audit.audit_event(tenant_id, id)
);
CREATE INDEX identity_staff_maintainer_account
    ON int001_private.identity_staff_maintainer (tenant_id, account_id);

CREATE TABLE int001_private.identity_staff_maintainer_revocation (
    tenant_id uuid NOT NULL,
    maintainer_id uuid NOT NULL,
    audit_id text NOT NULL,
    PRIMARY KEY (tenant_id, maintainer_id),
    FOREIGN KEY (tenant_id, maintainer_id) REFERENCES int001_private.identity_staff_maintainer,
    FOREIGN KEY (tenant_id, audit_id) REFERENCES audit.audit_event(tenant_id, id)
);

CREATE FUNCTION int001_private.identity_guard_maintainer_audit() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE audit_id text;
DECLARE capability_id uuid;
DECLARE required_event text;
BEGIN
    IF TG_TABLE_NAME = 'identity_staff_maintainer' THEN
        audit_id := NEW.authorization_audit_id;
        capability_id := NEW.id;
        required_event := 'staff_identity.maintainer_authorized';
    ELSE
        audit_id := NEW.audit_id;
        capability_id := NEW.maintainer_id;
        required_event := 'staff_identity.maintainer_revoked';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM audit.audit_event event
        WHERE (event.tenant_id, event.id, event.event_type) = (NEW.tenant_id, audit_id, required_event)
          AND event.resource_type = 'staff_identity_maintainer'
          AND event.resource_id = capability_id::text
          AND event.outcome = 'succeeded' AND nullif(btrim(event.actor_id), '') IS NOT NULL
    ) THEN
        RAISE EXCEPTION 'Attributable institutional maintenance audit required' USING ERRCODE = '23514';
    END IF;
    IF TG_TABLE_NAME = 'identity_staff_maintainer' THEN
        IF EXISTS (
            SELECT 1 FROM audit.audit_event event
            WHERE (event.tenant_id, event.id) = (NEW.tenant_id, audit_id)
              AND (lower(btrim(event.actor_id)) = NEW.account_id::text OR EXISTS (
                  -- An institutional operator outside the account registry has no UUID.
                  SELECT 1 FROM int001_private.identity_staff_persons(NEW.tenant_id,
                      CASE WHEN pg_input_is_valid(btrim(event.actor_id), 'uuid')
                           THEN btrim(event.actor_id)::uuid END) authorizer
                  JOIN int001_private.identity_staff_persons(NEW.tenant_id, NEW.account_id, NEW.person_id) subject
                    USING (person_id)
              ))
        ) THEN
            RAISE EXCEPTION 'A maintainer cannot authorize their own capability' USING ERRCODE = '23514';
        END IF;
        -- An exclusion constraint cannot see the separate revocation history, so
        -- check live periods here. The tenant fence trigger runs first by name and
        -- serializes writers. An older snapshot could miss a committed period.
        IF current_setting('transaction_isolation') <> 'read committed' THEN
            RAISE EXCEPTION 'Maintainer authorization requires read committed isolation' USING ERRCODE = '25000';
        END IF;
        IF EXISTS (
            SELECT 1 FROM int001_private.identity_staff_maintainer live
            WHERE (live.tenant_id, live.account_id) = (NEW.tenant_id, NEW.account_id)
              AND live.validity && NEW.validity
              AND NOT EXISTS (
                  SELECT 1 FROM int001_private.identity_staff_maintainer_revocation revoked
                  WHERE (revoked.tenant_id, revoked.maintainer_id) = (live.tenant_id, live.id)
              )
        ) THEN
            RAISE EXCEPTION 'The account already has a live maintainer authorization in this period'
                USING ERRCODE = '23P01';
        END IF;
    END IF;
    RETURN NEW;
END $$;

REVOKE ALL ON FUNCTION int001_private.identity_guard_maintainer_audit() FROM PUBLIC, qisha_app;
CREATE TRIGGER identity_staff_maintainer_audit BEFORE INSERT ON int001_private.identity_staff_maintainer
    FOR EACH ROW EXECUTE FUNCTION int001_private.identity_guard_maintainer_audit();
CREATE TRIGGER identity_staff_maintainer_audit BEFORE INSERT ON int001_private.identity_staff_maintainer_revocation
    FOR EACH ROW EXECUTE FUNCTION int001_private.identity_guard_maintainer_audit();

CREATE TABLE int001_private.identity_staff_maintenance_request (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    account_id uuid NOT NULL,
    person_id uuid NOT NULL,
    operation text NOT NULL CHECK (operation IN ('provision', 'bind', 'correct', 'correct_new_person', 'revoke')),
    expected_binding_id uuid,
    requested_by uuid NOT NULL,
    requested_by_person_id uuid NOT NULL,
    maintainer_id uuid NOT NULL,
    evidence_sha256 bytea NOT NULL CHECK (octet_length(evidence_sha256) = 32),
    audit_id text NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, account_id) REFERENCES core.user_account(tenant_id, id),
    FOREIGN KEY (tenant_id, requested_by) REFERENCES core.user_account(tenant_id, id),
    FOREIGN KEY (tenant_id, maintainer_id) REFERENCES int001_private.identity_staff_maintainer,
    FOREIGN KEY (tenant_id, audit_id) REFERENCES audit.audit_event(tenant_id, id),
    UNIQUE (tenant_id, id, account_id, person_id, operation),
    CHECK (account_id <> requested_by)
);

CREATE TABLE int001_private.identity_staff_binding_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    account_id uuid NOT NULL,
    person_id uuid NOT NULL,
    operation text NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    request_id uuid NOT NULL,
    approved_by uuid NOT NULL,
    approved_by_person_id uuid NOT NULL,
    maintainer_id uuid NOT NULL,
    audit_id text NOT NULL,
    PRIMARY KEY (tenant_id, id),
    UNIQUE (tenant_id, id, account_id, person_id),
    UNIQUE (tenant_id, id, account_id),
    UNIQUE (tenant_id, request_id),
    UNIQUE (tenant_id, account_id, revision),
    CHECK (account_id <> approved_by),
    FOREIGN KEY (tenant_id, person_id) REFERENCES int001_private.identity_staff_person,
    FOREIGN KEY (tenant_id, request_id, account_id, person_id, operation)
        REFERENCES int001_private.identity_staff_maintenance_request
            (tenant_id, id, account_id, person_id, operation),
    FOREIGN KEY (tenant_id, approved_by) REFERENCES core.user_account(tenant_id, id),
    FOREIGN KEY (tenant_id, maintainer_id) REFERENCES int001_private.identity_staff_maintainer,
    FOREIGN KEY (tenant_id, audit_id) REFERENCES audit.audit_event(tenant_id, id)
);

ALTER TABLE int001_private.identity_staff_maintenance_request
    ADD FOREIGN KEY (tenant_id, expected_binding_id, account_id)
        REFERENCES int001_private.identity_staff_binding_event(tenant_id, id, account_id);

CREATE INDEX staff_identity_history_person
    ON int001_private.identity_staff_binding_event (tenant_id, person_id, account_id);

DO $$
DECLARE relation regclass;
BEGIN
    FOREACH relation IN ARRAY ARRAY[
        'int001_private.identity_staff_person',
        'int001_private.identity_staff_maintainer',
        'int001_private.identity_staff_maintainer_revocation',
        'int001_private.identity_staff_maintenance_request',
        'int001_private.identity_staff_binding_event'
    ]::regclass[] LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', relation);
        EXECUTE format('ALTER TABLE %s FORCE ROW LEVEL SECURITY', relation);
        EXECUTE format('CREATE POLICY identity_scope ON %s TO qisha_f05_03_owner
            USING (tenant_id = app.current_tenant()) WITH CHECK (tenant_id = app.current_tenant())', relation);
        EXECUTE format('REVOKE ALL ON TABLE %s FROM PUBLIC, qisha_app', relation);
        EXECUTE format('CREATE TRIGGER identity_history_immutable BEFORE UPDATE OR DELETE ON %s
            FOR EACH ROW EXECUTE FUNCTION audit.reject_event_mutation()', relation);
        EXECUTE format('CREATE TRIGGER identity_authority_fence BEFORE INSERT ON %s
            FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write()', relation);
    END LOOP;
END $$;

-- Neither a correction, a revocation nor a new maintainer authorization erases
-- an account's verified historical attribution. Use the full connected component
-- of both registers, including bridges through other accounts.
CREATE FUNCTION int001_private.identity_staff_persons(
    institution uuid, account uuid, proposed_person uuid DEFAULT NULL
) RETURNS TABLE (person_id uuid)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH RECURSIVE attributed(account_id, person_id) AS NOT MATERIALIZED (
        SELECT event.account_id, event.person_id FROM int001_private.identity_staff_binding_event event
        WHERE event.tenant_id = institution
        UNION ALL
        SELECT maintainer.account_id, maintainer.person_id FROM int001_private.identity_staff_maintainer maintainer
        WHERE maintainer.tenant_id = institution
    ), related(id) AS (
        (SELECT known.person_id FROM attributed known WHERE known.account_id = account
         UNION
         SELECT proposed_person WHERE proposed_person IS NOT NULL)
        UNION
        SELECT next_link.person_id FROM related
        JOIN attributed prior_link ON prior_link.person_id = related.id
        JOIN attributed next_link ON next_link.account_id = prior_link.account_id
    )
    SELECT id FROM related;
$$;

CREATE FUNCTION int001_private.identity_current_maintainer(
    institution uuid, actor uuid, checked_at timestamptz
) RETURNS int001_private.identity_staff_maintainer
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT maintainer.* FROM int001_private.identity_staff_maintainer maintainer
    JOIN core.user_account account
      ON (account.tenant_id, account.id) = (maintainer.tenant_id, maintainer.account_id)
    WHERE (maintainer.tenant_id, maintainer.account_id) = (institution, actor)
      AND maintainer.validity @> checked_at AND account.active
      AND NOT EXISTS (
          SELECT 1 FROM int001_private.identity_staff_maintainer_revocation revoked
          WHERE (revoked.tenant_id, revoked.maintainer_id) = (maintainer.tenant_id, maintainer.id)
      )
      AND coalesce((
          SELECT event.person_id = maintainer.person_id AND event.operation <> 'revoke'
          FROM int001_private.identity_staff_binding_event event
          WHERE (event.tenant_id, event.account_id) = (institution, actor)
          ORDER BY event.revision DESC LIMIT 1
      ), true);
$$;

CREATE FUNCTION int001_private.identity_staff_request_valid(
    institution uuid, account uuid, person uuid, command text, expected uuid
) RETURNS boolean
LANGUAGE plpgsql STABLE SET search_path = pg_catalog AS $$
DECLARE prior int001_private.identity_staff_binding_event;
DECLARE known boolean;
BEGIN
    SELECT * INTO prior FROM int001_private.identity_staff_binding_event event
    WHERE (event.tenant_id, event.account_id) = (institution, account)
    ORDER BY event.revision DESC LIMIT 1;

    IF prior.id IS DISTINCT FROM expected OR person IS NULL OR command IS NULL OR NOT EXISTS (
        SELECT 1 FROM core.user_account target
        -- A suspended account can be a party to past evidence. Recording who it
        -- belongs to changes neither its status nor its authority.
        WHERE (target.tenant_id, target.id) = (institution, account)
    ) THEN
        RETURN false;
    END IF;
    SELECT EXISTS (
        SELECT 1 FROM int001_private.identity_staff_person verified
        WHERE (verified.tenant_id, verified.id) = (institution, person)
    ) INTO known;
    RETURN CASE command
        WHEN 'provision' THEN NOT known AND prior.id IS NULL
        WHEN 'bind' THEN known AND (prior.id IS NULL OR prior.operation = 'revoke')
        WHEN 'correct' THEN known AND prior.operation <> 'revoke' AND prior.person_id <> person
        WHEN 'correct_new_person' THEN NOT known AND prior.operation <> 'revoke' AND prior.person_id <> person
        WHEN 'revoke' THEN prior.operation <> 'revoke' AND prior.person_id = person
        ELSE false
    END IS TRUE;
END $$;

-- A refusal returns NULL after it stores this event. The caller must commit
-- before it reports the refusal. The identifier is given only for a request
-- that exists in this tenant.
CREATE FUNCTION int001_private.deny_staff_identity(
    actor uuid, active_role text, attempted text, change_id uuid, reason text
) RETURNS void
LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, reason_code
    ) VALUES (app.current_tenant(), gen_random_uuid()::text, clock_timestamp(), 'access.denied', actor::text,
        active_role, 'staff_identity_request', change_id::text, attempted, 'denied', reason);
$$;

CREATE FUNCTION int001_private.request_staff_identity(
    session_proof text, csrf_proof text, account uuid, person uuid, command text, expected uuid, evidence bytea
) RETURNS uuid
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE maintainer int001_private.identity_staff_maintainer;
DECLARE request_id uuid := gen_random_uuid();
DECLARE event_id text := gen_random_uuid()::text;
DECLARE checked_at timestamptz;
DECLARE refusal text;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND THEN
        refusal := 'unauthenticated';
    ELSIF actor.csrf_valid IS NOT TRUE THEN
        refusal := 'csrf_rejected';
    ELSIF actor.fresh_step_up IS NOT TRUE THEN
        refusal := 'step_up_required';
    ELSE
        checked_at := clock_timestamp();
        SELECT * INTO maintainer FROM int001_private.identity_current_maintainer(
            actor.tenant_id, actor.user_id, checked_at);
        IF maintainer.id IS NULL THEN
            refusal := 'authorization_denied';
        ELSIF account IS NULL OR octet_length(evidence) IS DISTINCT FROM 32 THEN
            refusal := 'invalid_request';
        ELSIF account = actor.user_id OR EXISTS (
            SELECT 1 FROM int001_private.identity_staff_persons(actor.tenant_id, account, person) target
            JOIN int001_private.identity_staff_persons(actor.tenant_id, actor.user_id, maintainer.person_id) requester
              USING (person_id)
        ) THEN
            refusal := 'separation_of_duties';
        ELSIF NOT int001_private.identity_staff_request_valid(actor.tenant_id, account, person, command, expected) THEN
            refusal := 'state_conflict';
        END IF;
    END IF;
    IF refusal IS NOT NULL THEN
        PERFORM int001_private.deny_staff_identity(actor.user_id, actor.active_role, 'C', NULL, refusal);
        RETURN NULL;
    END IF;

    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, reason_code
    ) VALUES (actor.tenant_id, event_id, checked_at, 'staff_identity.change_requested', actor.user_id::text,
        actor.active_role, 'staff_identity_request', request_id::text, 'C', 'succeeded', command);
    INSERT INTO int001_private.identity_staff_maintenance_request (
        tenant_id, id, account_id, person_id, operation, expected_binding_id,
        requested_by, requested_by_person_id, maintainer_id, evidence_sha256, audit_id
    ) VALUES (actor.tenant_id, request_id, account, person, command, expected,
        actor.user_id, maintainer.person_id, maintainer.id, evidence, event_id);
    RETURN request_id;
END $$;

CREATE FUNCTION int001_private.approve_staff_identity(session_proof text, csrf_proof text, change_id uuid)
RETURNS uuid LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE approver int001_private.identity_staff_maintainer;
DECLARE proposer int001_private.identity_staff_maintainer;
DECLARE proposal int001_private.identity_staff_maintenance_request;
DECLARE binding_id uuid := gen_random_uuid();
DECLARE event_id text := gen_random_uuid()::text;
DECLARE checked_at timestamptz;
DECLARE next_revision bigint;
DECLARE refusal text;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(session_proof, true, csrf_proof);
    IF NOT FOUND THEN
        refusal := 'unauthenticated';
    ELSIF actor.csrf_valid IS NOT TRUE THEN
        refusal := 'csrf_rejected';
    ELSIF actor.fresh_step_up IS NOT TRUE THEN
        refusal := 'step_up_required';
    ELSE
        checked_at := clock_timestamp();
        SELECT * INTO approver FROM int001_private.identity_current_maintainer(
            actor.tenant_id, actor.user_id, checked_at);
        SELECT * INTO proposal FROM int001_private.identity_staff_maintenance_request request
        WHERE (request.tenant_id, request.id) = (actor.tenant_id, change_id);
        SELECT * INTO proposer FROM int001_private.identity_current_maintainer(
            actor.tenant_id, proposal.requested_by, checked_at);
        IF approver.id IS NULL THEN
            refusal := 'authorization_denied';
        ELSIF proposal.id IS NULL THEN
            refusal := 'not_found';
        ELSIF actor.user_id IN (proposal.account_id, proposal.requested_by) OR EXISTS (
           WITH checker AS (
               SELECT person_id FROM int001_private.identity_staff_persons(
                   actor.tenant_id, actor.user_id, approver.person_id)
           ), requester AS (
               SELECT person_id FROM int001_private.identity_staff_persons(
                   actor.tenant_id, proposal.requested_by, proposal.requested_by_person_id)
           ), subject AS (
               SELECT person_id FROM int001_private.identity_staff_persons(
                   actor.tenant_id, proposal.account_id, proposal.person_id)
           )
           SELECT 1 FROM checker JOIN requester USING (person_id)
           UNION ALL
           SELECT 1 FROM checker JOIN subject USING (person_id)
           UNION ALL
           SELECT 1 FROM requester JOIN subject USING (person_id)
        ) THEN
            refusal := 'separation_of_duties';
        ELSIF proposer.id IS DISTINCT FROM proposal.maintainer_id
           OR proposer.person_id IS DISTINCT FROM proposal.requested_by_person_id
           OR NOT int001_private.identity_staff_request_valid(actor.tenant_id, proposal.account_id,
               proposal.person_id, proposal.operation, proposal.expected_binding_id) THEN
            refusal := 'state_conflict';
        END IF;
    END IF;
    IF refusal IS NOT NULL THEN
        PERFORM int001_private.deny_staff_identity(actor.user_id, actor.active_role, 'A', proposal.id, refusal);
        RETURN NULL;
    END IF;

    -- The request check above, under the tenant's write fence, proved a new person.
    IF proposal.operation IN ('provision', 'correct_new_person') THEN
        INSERT INTO int001_private.identity_staff_person (tenant_id, id)
        VALUES (actor.tenant_id, proposal.person_id);
    END IF;
    SELECT coalesce(max(event.revision), 0) + 1 INTO next_revision
    FROM int001_private.identity_staff_binding_event event
    WHERE (event.tenant_id, event.account_id) = (actor.tenant_id, proposal.account_id);

    INSERT INTO audit.audit_event (
        tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, reason_code
    ) VALUES (actor.tenant_id, event_id, checked_at, 'staff_identity.change_approved',
        actor.user_id::text, actor.active_role, 'staff_identity_request', change_id::text,
        'A', 'succeeded', proposal.operation);
    INSERT INTO int001_private.identity_staff_binding_event (
        tenant_id, id, account_id, person_id, operation, revision, request_id,
        approved_by, approved_by_person_id, maintainer_id, audit_id
    ) VALUES (actor.tenant_id, binding_id, proposal.account_id, proposal.person_id, proposal.operation,
        next_revision, proposal.id, actor.user_id, approver.person_id, approver.id, event_id);
    RETURN binding_id;
END $$;

REVOKE ALL ON FUNCTION
    int001_private.identity_staff_persons(uuid, uuid, uuid),
    int001_private.identity_current_maintainer(uuid, uuid, timestamptz),
    int001_private.identity_staff_request_valid(uuid, uuid, uuid, text, uuid),
    int001_private.deny_staff_identity(uuid, text, text, uuid, text),
    int001_private.request_staff_identity(text, text, uuid, uuid, text, uuid, bytea),
    int001_private.approve_staff_identity(text, text, uuid)
FROM PUBLIC, qisha_app;

RESET ROLE;
