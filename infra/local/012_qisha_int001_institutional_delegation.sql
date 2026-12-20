-- Controlled C-AUTH-06/OD-17 extension. No institutional capability is
-- installed by this migration. Two-person external evidence is mandatory.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use the disposable F05-03 loopback database';
    END IF;
END;
$$;
SET ROLE qisha_f05_03_owner;

CREATE TABLE int001_private.institutional_capability (
    tenant_id uuid NOT NULL,
    token_sha256 bytea NOT NULL CHECK (octet_length(token_sha256)=32),
    issuer_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid NOT NULL,
    group_id uuid,
    operator_one uuid NOT NULL,
    operator_two uuid NOT NULL,
    evidence_sha256 bytea NOT NULL CHECK (octet_length(evidence_sha256)=32),
    validity tstzrange NOT NULL CHECK (NOT isempty(validity) AND NOT lower_inf(validity) AND NOT upper_inf(validity)
                                      AND isfinite(lower(validity)) AND isfinite(upper(validity))),
    revoked_at timestamptz,
    purpose text NOT NULL DEFAULT 'r02_authority_review'
        CHECK (purpose IN ('r02_authority_review', 'r07_skill_group_review')
            OR int001_private.definition_review_purpose(purpose)),
    PRIMARY KEY (tenant_id,token_sha256),
    FOREIGN KEY (tenant_id,issuer_id) REFERENCES core.user_account(tenant_id,id),
    FOREIGN KEY (tenant_id,program_id,cohort_id) REFERENCES core.cohort(tenant_id,program_id,id),
    FOREIGN KEY (tenant_id,program_id,cohort_id,group_id) REFERENCES core.cohort_group(tenant_id,program_id,cohort_id,id),
    CHECK (operator_one<>operator_two AND issuer_id NOT IN (operator_one,operator_two)),
    CHECK (purpose IN ('r02_authority_review','m04:attempt-policies:approve') OR group_id IS NOT NULL)
);
ALTER TABLE int001_private.institutional_capability ENABLE ROW LEVEL SECURITY;
ALTER TABLE int001_private.institutional_capability FORCE ROW LEVEL SECURITY;
CREATE POLICY institutional_capability_owner ON int001_private.institutional_capability TO qisha_f05_03_owner
    USING (true) WITH CHECK (true);
CREATE TRIGGER authority_fence BEFORE INSERT OR UPDATE OR DELETE ON int001_private.institutional_capability
    FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write();

ALTER TABLE gov.independent_delegation
    ADD COLUMN institutional_capability_sha256 bytea,
    ADD FOREIGN KEY (tenant_id, institutional_capability_sha256)
        REFERENCES int001_private.institutional_capability(tenant_id, token_sha256),
    ADD CHECK (purpose = 'r02_authority_review' OR institutional_capability_sha256 IS NOT NULL),
    ADD FOREIGN KEY (tenant_id,program_id,cohort_id) REFERENCES core.cohort(tenant_id,program_id,id),
    ADD FOREIGN KEY (tenant_id,program_id,cohort_id,group_id) REFERENCES core.cohort_group(tenant_id,program_id,cohort_id,id),
    ADD CHECK (NOT covers_descendants OR (cohort_id IS NOT NULL AND group_id IS NULL AND institutional_evidence IS NOT NULL)),
    ADD CHECK (institutional_evidence IS NULL OR (program_id IS NOT NULL AND cohort_id IS NOT NULL
        AND scope_ref IS NOT DISTINCT FROM coalesce(group_id,cohort_id)));

CREATE TABLE int001_private.institutional_issuance_receipt (
    tenant_id uuid NOT NULL,
    issuer_id uuid NOT NULL,
    issuance_key uuid NOT NULL,
    payload_sha256 bytea NOT NULL CHECK (octet_length(payload_sha256)=32),
    delegation_id uuid NOT NULL,
    purpose text NOT NULL DEFAULT 'r02_authority_review'
        CHECK (purpose IN ('r02_authority_review', 'r07_skill_group_review')
            OR int001_private.definition_review_purpose(purpose)),
    PRIMARY KEY (tenant_id,issuer_id,issuance_key,purpose),
    UNIQUE (tenant_id,delegation_id),
    FOREIGN KEY (tenant_id,issuer_id) REFERENCES core.user_account(tenant_id,id),
    FOREIGN KEY (tenant_id,delegation_id) REFERENCES gov.independent_delegation(tenant_id,id)
);
ALTER TABLE int001_private.institutional_issuance_receipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE int001_private.institutional_issuance_receipt FORCE ROW LEVEL SECURITY;
CREATE POLICY institutional_receipt_read ON int001_private.institutional_issuance_receipt
    FOR SELECT TO qisha_f05_03_owner USING (true);
CREATE POLICY institutional_receipt_append ON int001_private.institutional_issuance_receipt
    FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);

CREATE TABLE audit.institutional_delegation_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    delegation_id uuid NOT NULL,
    issuer_id uuid NOT NULL,
    evidence_sha256 bytea NOT NULL CHECK (octet_length(evidence_sha256)=32),
    action text NOT NULL CHECK (action IN ('issued','withdrawn')),
    reason_code text NOT NULL CHECK (reason_code ~ '^[a-z][a-z0-9_]{0,79}$'),
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY(tenant_id,id),
    FOREIGN KEY(tenant_id,delegation_id) REFERENCES gov.independent_delegation(tenant_id,id),
    FOREIGN KEY(tenant_id,issuer_id) REFERENCES core.user_account(tenant_id,id)
);
ALTER TABLE audit.institutional_delegation_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.institutional_delegation_event FORCE ROW LEVEL SECURITY;
CREATE POLICY institutional_event_append ON audit.institutional_delegation_event FOR INSERT TO qisha_f05_03_owner WITH CHECK(true);

CREATE FUNCTION int001_private.institutional_delegation(capability text, operation_ref uuid, expert uuid, program uuid,
    cohort uuid, exact_group uuid, begins timestamptz, ends timestamptz, approve boolean, revoke boolean,
    withdraw boolean, reason text, grant_purpose text) RETURNS uuid
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE tenant uuid := int001_private.lock_m01_tenant();
DECLARE authority int001_private.institutional_capability;
DECLARE checked_at timestamptz := clock_timestamp();
DECLARE exact_scope boolean := grant_purpose <> 'r02_authority_review';
DECLARE epoch bigint;
DECLARE delegation gov.independent_delegation;
DECLARE event_id uuid := gen_random_uuid();
DECLARE target uuid;
DECLARE payload_digest bytea;
DECLARE prior int001_private.institutional_issuance_receipt;
BEGIN
    IF tenant IS NULL OR capability IS NULL OR char_length(capability) NOT BETWEEN 32 AND 256
       OR operation_ref IS NULL OR withdraw IS NULL OR reason IS NULL OR reason !~ '^[a-z][a-z0-9_]{0,79}$' THEN RETURN NULL; END IF;
    SELECT * INTO authority FROM int001_private.institutional_capability AS c
        WHERE (c.tenant_id,c.token_sha256)=(tenant,sha256(convert_to(capability,'UTF8')))
          AND c.revoked_at IS NULL AND c.validity @> checked_at;
    IF NOT FOUND OR authority.purpose IS DISTINCT FROM grant_purpose
        OR NOT EXISTS (SELECT 1 FROM core.user_account AS u
        WHERE (u.tenant_id,u.id)=(tenant,authority.issuer_id) AND u.active) THEN RETURN NULL; END IF;
    IF withdraw THEN
        target := operation_ref;
        SELECT * INTO delegation FROM gov.independent_delegation AS d WHERE (d.tenant_id,d.id)=(tenant,target);
        IF NOT FOUND OR delegation.purpose IS DISTINCT FROM grant_purpose
            OR delegation.institutional_evidence IS NULL OR delegation.revoked_at IS NOT NULL
            OR (delegation.program_id,delegation.cohort_id) IS DISTINCT FROM (authority.program_id,authority.cohort_id)
            OR ((exact_scope OR authority.group_id IS NOT NULL) AND authority.group_id IS DISTINCT FROM delegation.group_id)
            OR (exact_scope
                AND delegation.expert_id IN (authority.issuer_id,authority.operator_one,authority.operator_two))
            THEN RETURN NULL; END IF;
        UPDATE gov.independent_delegation SET revoked_at=checked_at WHERE (tenant_id,id)=(tenant,target);
    ELSE
        IF expert IS NULL OR expert IN (authority.issuer_id,authority.operator_one,authority.operator_two)
            OR (program,cohort) IS DISTINCT FROM (authority.program_id,authority.cohort_id)
            OR ((exact_scope OR authority.group_id IS NOT NULL) AND authority.group_id IS DISTINCT FROM exact_group)
            OR begins IS NULL OR ends IS NULL OR NOT isfinite(begins) OR NOT isfinite(ends)
            OR begins>checked_at OR ends<=checked_at OR ends<=begins
            OR NOT tstzrange(begins,ends) <@ authority.validity
            OR approve IS NULL OR revoke IS NULL OR NOT (approve OR revoke) THEN RETURN NULL; END IF;
        IF exact_group IS NOT NULL AND NOT EXISTS(SELECT 1 FROM core.cohort_group AS g
            WHERE (g.tenant_id,g.program_id,g.cohort_id,g.id)=(tenant,program,cohort,exact_group)) THEN RETURN NULL; END IF;
        SELECT u.auth_epoch INTO epoch FROM core.user_account AS u WHERE (u.tenant_id,u.id)=(tenant,expert) AND u.active;
        IF NOT FOUND OR NOT EXISTS(SELECT 1 FROM gov.role_assignment AS r
            WHERE (r.tenant_id,r.user_id,r.role)=(tenant,expert,'ExpertApprover') AND r.revoked_at IS NULL
              AND r.validity @> checked_at AND (r.program_id IS NULL OR r.program_id=program)
              AND (r.cohort_id IS NULL OR r.cohort_id=cohort)
              AND (r.group_id IS NULL OR r.group_id=exact_group))
            OR NOT EXISTS(SELECT 1 FROM core.staff_assignment AS a
              WHERE (a.tenant_id,a.user_id,a.program_id,a.cohort_id,a.duty)=(tenant,expert,program,cohort,'reviewer')
                AND a.group_id IS NULL AND a.revoked_at IS NULL AND a.validity @> checked_at) THEN RETURN NULL; END IF;
        -- The capability authenticates a current issuer, and the tenant fence
        -- orders this receipt lookup with issuance and withdrawal.
        payload_digest := sha256(convert_to(jsonb_build_array(program,cohort,exact_group,expert,
            extract(epoch FROM begins),extract(epoch FROM ends),approve,revoke,reason)::text,'UTF8'));
        SELECT * INTO prior FROM int001_private.institutional_issuance_receipt AS r
            WHERE (r.tenant_id,r.issuer_id,r.issuance_key,r.purpose)
                =(tenant,authority.issuer_id,operation_ref,grant_purpose);
        IF FOUND THEN
            IF prior.payload_sha256 <> payload_digest THEN RETURN NULL; END IF;
            SELECT * INTO delegation FROM gov.independent_delegation AS d
                WHERE (d.tenant_id,d.id)=(tenant,prior.delegation_id)
                  AND d.purpose=grant_purpose AND d.revoked_at IS NULL AND d.validity @> checked_at AND d.auth_epoch=epoch
                  AND (NOT exact_scope
                       OR d.institutional_capability_sha256 = authority.token_sha256);
            IF NOT FOUND THEN RETURN NULL; END IF;
            RETURN delegation.id;
        END IF;
        IF exact_scope AND EXISTS (
            SELECT 1 FROM gov.independent_delegation AS d
            WHERE (d.tenant_id,d.expert_id,d.program_id,d.cohort_id,d.auth_epoch,d.purpose)
                  =(tenant,expert,program,cohort,epoch,grant_purpose)
              AND d.group_id IS NOT DISTINCT FROM exact_group
              AND d.revoked_at IS NULL AND d.validity && tstzrange(begins,ends)
        ) THEN RETURN NULL; END IF;
        target := gen_random_uuid();
        INSERT INTO gov.independent_delegation(tenant_id,id,expert_id,delegated_by,scope_ref,auth_epoch,validity,
            approval_ref,may_approve,may_revoke,program_id,cohort_id,group_id,covers_descendants,institutional_evidence,
            purpose,institutional_capability_sha256)
            VALUES(tenant,target,expert,authority.issuer_id,coalesce(exact_group,cohort),epoch,tstzrange(begins,ends),
                event_id,approve,revoke,program,cohort,exact_group,NOT exact_scope AND exact_group IS NULL,authority.evidence_sha256,
                grant_purpose,CASE WHEN exact_scope THEN authority.token_sha256 END);
        INSERT INTO int001_private.institutional_issuance_receipt
            VALUES(tenant,authority.issuer_id,operation_ref,payload_digest,target,grant_purpose);
    END IF;
    INSERT INTO audit.institutional_delegation_event VALUES(tenant,event_id,target,authority.issuer_id,
        authority.evidence_sha256,CASE WHEN withdraw THEN 'withdrawn' ELSE 'issued' END,reason,checked_at);
    RETURN target;
END;
$$;
REVOKE ALL ON FUNCTION int001_private.institutional_delegation(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,
    boolean,boolean,boolean,text,text) FROM PUBLIC;

CREATE FUNCTION app.int001_institutional_delegation(capability text, operation_ref uuid, expert uuid, program uuid,
    cohort uuid, exact_group uuid, begins timestamptz, ends timestamptz, approve boolean, revoke boolean,
    withdraw boolean, reason text) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT int001_private.institutional_delegation(capability,operation_ref,expert,program,cohort,exact_group,
        begins,ends,approve,revoke,withdraw,reason,'r02_authority_review');
$$;

CREATE FUNCTION app.int001_r07_group_review(capability text, operation_ref uuid, expert uuid, program uuid,
    cohort uuid, exact_group uuid, begins timestamptz, ends timestamptz, withdraw boolean, reason text) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT int001_private.institutional_delegation(capability,operation_ref,expert,program,cohort,exact_group,
        begins,ends,true,false,withdraw,reason,'r07_skill_group_review');
$$;
REVOKE ALL ON FUNCTION app.int001_institutional_delegation(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,boolean,boolean,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_institutional_delegation(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,boolean,boolean,text) TO qisha_int001_m01;
REVOKE ALL ON FUNCTION app.int001_r07_group_review(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_r07_group_review(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,text) TO qisha_int001_m01;

CREATE FUNCTION app.int001_definition_review(capability text, operation_ref uuid, expert uuid, program uuid,
    cohort uuid, exact_group uuid, begins timestamptz, ends timestamptz, withdraw boolean,
    reason text, purpose text) RETURNS uuid
LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT int001_private.institutional_delegation(capability,operation_ref,expert,program,cohort,exact_group,
        begins,ends,true,false,withdraw,reason,purpose)
    WHERE int001_private.definition_review_purpose(purpose);
$$;
REVOKE ALL ON FUNCTION app.int001_definition_review(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_definition_review(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,text,text) TO qisha_int001_m01;

-- Callers hold the same transaction fence used to authenticate the session.
CREATE FUNCTION int001_private.definition_review_ref(
    p_tenant uuid, p_reviewer uuid, p_epoch bigint, p_session uuid,
    p_program uuid, p_cohort uuid, p_group uuid, p_drafter uuid, p_purpose text
) RETURNS uuid
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT d.id FROM gov.independent_delegation AS d
    JOIN int001_private.institutional_capability AS c
        ON (c.tenant_id,c.token_sha256)=(d.tenant_id,d.institutional_capability_sha256)
    JOIN core.user_account AS issuer ON (issuer.tenant_id,issuer.id)=(d.tenant_id,d.delegated_by)
    WHERE (d.tenant_id,d.expert_id,d.auth_epoch,d.program_id,d.cohort_id)
        =(p_tenant,p_reviewer,p_epoch,p_program,p_cohort)
      AND d.group_id IS NOT DISTINCT FROM p_group
      AND p_tenant = app.current_tenant()
      AND d.purpose = p_purpose AND d.revoked_at IS NULL AND d.validity @> clock_timestamp()
      AND c.purpose = d.purpose AND c.revoked_at IS NULL AND c.validity @> clock_timestamp()
      AND (c.issuer_id,c.program_id,c.cohort_id)=(d.delegated_by,d.program_id,d.cohort_id)
      AND c.group_id IS NOT DISTINCT FROM d.group_id
      AND c.evidence_sha256 = d.institutional_evidence AND issuer.active
      AND p_drafter NOT IN (d.expert_id,d.delegated_by)
      AND EXISTS (
          SELECT 1 FROM int001_private.session_scope(p_tenant,p_session,p_program,p_cohort,p_group)
      )
      AND EXISTS (
          SELECT 1 FROM core.staff_assignment AS staff
          WHERE (staff.tenant_id,staff.user_id,staff.program_id,staff.cohort_id,staff.duty)
              =(p_tenant,p_reviewer,p_program,p_cohort,'reviewer')
            AND staff.group_id IS NULL AND staff.revoked_at IS NULL AND staff.validity @> clock_timestamp()
      )
    ORDER BY d.id LIMIT 1;
$$;

CREATE FUNCTION int001_private.definition_review_matches(
    p_tenant uuid, p_program uuid, p_cohort uuid, p_group uuid, p_reviewer uuid,
    p_drafter uuid, p_occurred_at timestamptz, p_versions text[], p_purpose text
) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT EXISTS (
        SELECT 1 FROM gov.independent_delegation AS d
        WHERE (d.tenant_id,d.program_id,d.cohort_id,d.expert_id)
            = (p_tenant,p_program,p_cohort,p_reviewer)
          AND d.group_id IS NOT DISTINCT FROM p_group
          AND p_tenant = app.current_tenant()
          AND d.purpose = p_purpose
          AND d.delegated_by <> p_drafter
          AND d.revoked_at IS NULL AND d.validity @> p_occurred_at
          AND p_versions[1] = (CASE WHEN p_purpose = 'r07_skill_group_review' THEN 'r07_group_review:'
              ELSE p_purpose || ':' END) || d.id::text
    );
$$;
REVOKE ALL ON FUNCTION int001_private.definition_review_ref(uuid,uuid,bigint,uuid,uuid,uuid,uuid,uuid,text),
    int001_private.definition_review_matches(uuid,uuid,uuid,uuid,uuid,uuid,timestamptz,text[],text) FROM PUBLIC;

RESET ROLE;
