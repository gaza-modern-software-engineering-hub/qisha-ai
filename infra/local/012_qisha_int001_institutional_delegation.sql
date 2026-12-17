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
    PRIMARY KEY (tenant_id,token_sha256),
    FOREIGN KEY (tenant_id,issuer_id) REFERENCES core.user_account(tenant_id,id),
    FOREIGN KEY (tenant_id,program_id,cohort_id) REFERENCES core.cohort(tenant_id,program_id,id),
    FOREIGN KEY (tenant_id,program_id,cohort_id,group_id) REFERENCES core.cohort_group(tenant_id,program_id,cohort_id,id),
    CHECK (operator_one<>operator_two AND issuer_id NOT IN (operator_one,operator_two))
);
ALTER TABLE int001_private.institutional_capability ENABLE ROW LEVEL SECURITY;
ALTER TABLE int001_private.institutional_capability FORCE ROW LEVEL SECURITY;
CREATE POLICY institutional_capability_owner ON int001_private.institutional_capability TO qisha_f05_03_owner
    USING (true) WITH CHECK (true);
CREATE TRIGGER authority_fence BEFORE INSERT OR UPDATE OR DELETE ON int001_private.institutional_capability
    FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write();

ALTER TABLE gov.independent_delegation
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
    PRIMARY KEY (tenant_id,issuer_id,issuance_key),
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

CREATE FUNCTION app.int001_institutional_delegation(capability text, operation_ref uuid, expert uuid, program uuid,
    cohort uuid, exact_group uuid, begins timestamptz, ends timestamptz, approve boolean, revoke boolean,
    withdraw boolean, reason text) RETURNS uuid
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE tenant uuid := int001_private.lock_m01_tenant();
DECLARE authority int001_private.institutional_capability;
DECLARE checked_at timestamptz := clock_timestamp();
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
    IF NOT FOUND OR NOT EXISTS (SELECT 1 FROM core.user_account AS u
        WHERE (u.tenant_id,u.id)=(tenant,authority.issuer_id) AND u.active) THEN RETURN NULL; END IF;
    IF withdraw THEN
        target := operation_ref;
        SELECT * INTO delegation FROM gov.independent_delegation AS d WHERE (d.tenant_id,d.id)=(tenant,target);
        IF NOT FOUND OR delegation.institutional_evidence IS NULL OR delegation.revoked_at IS NOT NULL
            OR (delegation.program_id,delegation.cohort_id) IS DISTINCT FROM (authority.program_id,authority.cohort_id)
            OR (authority.group_id IS NOT NULL AND authority.group_id IS DISTINCT FROM delegation.group_id) THEN RETURN NULL; END IF;
        UPDATE gov.independent_delegation SET revoked_at=checked_at WHERE (tenant_id,id)=(tenant,target);
    ELSE
        IF expert IS NULL OR expert IN (authority.issuer_id,authority.operator_one,authority.operator_two)
            OR (program,cohort) IS DISTINCT FROM (authority.program_id,authority.cohort_id)
            OR (authority.group_id IS NOT NULL AND authority.group_id IS DISTINCT FROM exact_group)
            OR begins IS NULL OR ends IS NULL OR NOT isfinite(begins) OR NOT isfinite(ends)
            OR begins>checked_at OR ends<=checked_at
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
            WHERE (r.tenant_id,r.issuer_id,r.issuance_key)=(tenant,authority.issuer_id,operation_ref);
        IF FOUND THEN
            IF prior.payload_sha256 <> payload_digest THEN RETURN NULL; END IF;
            SELECT * INTO delegation FROM gov.independent_delegation AS d
                WHERE (d.tenant_id,d.id)=(tenant,prior.delegation_id)
                  AND d.revoked_at IS NULL AND d.validity @> checked_at AND d.auth_epoch=epoch;
            IF NOT FOUND THEN RETURN NULL; END IF;
            RETURN delegation.id;
        END IF;
        target := gen_random_uuid();
        INSERT INTO gov.independent_delegation(tenant_id,id,expert_id,delegated_by,scope_ref,auth_epoch,validity,
            approval_ref,may_approve,may_revoke,program_id,cohort_id,group_id,covers_descendants,institutional_evidence)
            VALUES(tenant,target,expert,authority.issuer_id,coalesce(exact_group,cohort),epoch,tstzrange(begins,ends),
                event_id,approve,revoke,program,cohort,exact_group,exact_group IS NULL,authority.evidence_sha256);
        INSERT INTO int001_private.institutional_issuance_receipt
            VALUES(tenant,authority.issuer_id,operation_ref,payload_digest,target);
    END IF;
    INSERT INTO audit.institutional_delegation_event VALUES(tenant,event_id,target,authority.issuer_id,
        authority.evidence_sha256,CASE WHEN withdraw THEN 'withdrawn' ELSE 'issued' END,reason,checked_at);
    RETURN target;
END;
$$;
REVOKE ALL ON FUNCTION app.int001_institutional_delegation(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,boolean,boolean,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_institutional_delegation(text,uuid,uuid,uuid,uuid,uuid,timestamptz,timestamptz,boolean,boolean,boolean,text) TO qisha_int001_m01;
RESET ROLE;
