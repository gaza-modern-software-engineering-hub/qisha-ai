-- A-04/A-17/A-23 account-security state on the same M01 authority store.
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

ALTER TABLE core.user_account
    ADD COLUMN program_id uuid,
    ADD COLUMN cohort_id uuid,
    ADD COLUMN group_id uuid,
    ADD FOREIGN KEY (tenant_id, program_id) REFERENCES core.program (tenant_id, id),
    ADD FOREIGN KEY (tenant_id, program_id, cohort_id) REFERENCES core.cohort (tenant_id, program_id, id),
    ADD FOREIGN KEY (tenant_id, program_id, cohort_id, group_id) REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id),
    ADD CHECK (cohort_id IS NULL OR program_id IS NOT NULL),
    ADD CHECK (group_id IS NULL OR cohort_id IS NOT NULL);

CREATE TABLE gov.account_state_request (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    subject_id uuid NOT NULL,
    requester_id uuid NOT NULL,
    program_id uuid NOT NULL,
    cohort_id uuid,
    group_id uuid,
    account_version bigint NOT NULL,
    account_epoch bigint NOT NULL,
    requested_action text NOT NULL CHECK (requested_action IN ('suspend','reactivate')),
    reason_code text NOT NULL CHECK (reason_code IN ('security_hold','authorization_change','lost_access','initial_activation','policy_other')),
    request_note text,
    decision_note text,
    state text NOT NULL CHECK (state IN ('pending','approved','rejected','expired')),
    expires_at timestamptz NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, subject_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, requester_id) REFERENCES core.user_account (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id) REFERENCES core.program (tenant_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id) REFERENCES core.cohort (tenant_id, program_id, id),
    FOREIGN KEY (tenant_id, program_id, cohort_id, group_id) REFERENCES core.cohort_group (tenant_id, program_id, cohort_id, id)
);
CREATE UNIQUE INDEX account_state_one_pending ON gov.account_state_request (tenant_id, subject_id) WHERE state = 'pending';
ALTER TABLE gov.account_state_request ENABLE ROW LEVEL SECURITY;
ALTER TABLE gov.account_state_request FORCE ROW LEVEL SECURITY;
CREATE POLICY account_state_request_owner ON gov.account_state_request TO qisha_f05_03_owner USING (true) WITH CHECK (true);
CREATE TRIGGER authority_fence BEFORE INSERT OR UPDATE OR DELETE ON gov.account_state_request
    FOR EACH ROW EXECUTE FUNCTION int001_private.fence_authority_write();

CREATE TABLE audit.account_authority_event (
    tenant_id uuid NOT NULL,
    id uuid NOT NULL,
    request_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    event_type text NOT NULL CHECK (event_type IN ('user.state_change_requested','user.state_change_decided')),
    reason_code text NOT NULL CHECK (reason_code ~ '^[A-Za-z0-9_.-]{1,80}$'),
    before_version bigint NOT NULL,
    after_version bigint NOT NULL,
    occurred_at timestamptz NOT NULL,
    PRIMARY KEY (tenant_id, id),
    FOREIGN KEY (tenant_id, request_id) REFERENCES gov.account_state_request (tenant_id, id),
    FOREIGN KEY (tenant_id, actor_id) REFERENCES core.user_account (tenant_id, id)
);
ALTER TABLE audit.account_authority_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit.account_authority_event FORCE ROW LEVEL SECURITY;
CREATE POLICY account_event_append ON audit.account_authority_event FOR INSERT TO qisha_f05_03_owner WITH CHECK (true);

CREATE FUNCTION int001_private.account_state_receipt(request gov.account_state_request, checked_at timestamptz)
RETURNS jsonb LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT jsonb_build_object('receipt_id', request.id, 'state', CASE WHEN request.state = 'pending'
        AND request.expires_at <= checked_at THEN 'expired' ELSE request.state END);
$$;

CREATE FUNCTION int001_private.account_state_reviewer(request gov.account_state_request, expert uuid, epoch bigint,
    checked_at timestamptz) RETURNS boolean LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    SELECT expert NOT IN (request.requester_id, request.subject_id) AND EXISTS (
        SELECT 1 FROM gov.independent_delegation AS d WHERE (d.tenant_id,d.expert_id,d.auth_epoch) = (request.tenant_id,expert,epoch)
          AND d.purpose = 'r02_authority_review' AND d.may_decide_account
          AND d.revoked_at IS NULL AND d.validity @> checked_at
          AND d.delegated_by NOT IN (request.requester_id, request.subject_id)
          AND (d.scope_ref IS NULL OR d.scope_ref = coalesce(request.group_id,request.cohort_id,request.program_id)));
$$;

CREATE FUNCTION app.int001_request_account_state(proof text, csrf text, subject uuid, next_action text,
    account_tag text, reason text, note text, request_lifetime interval) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE account core.user_account;
DECLARE request gov.account_state_request;
DECLARE checked_at timestamptz;
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
    IF NOT FOUND THEN RETURN jsonb_build_object('code', 'unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN RETURN jsonb_build_object('code', 'csrf_rejected'); END IF;
    IF actor.active_role <> 'OrgAdmin' THEN RETURN jsonb_build_object('code', 'forbidden'); END IF;
    SELECT * INTO account FROM core.user_account AS a WHERE (a.tenant_id,a.id) = (actor.tenant_id,subject);
    IF NOT FOUND OR account.program_id IS NULL
        OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,
            account.program_id,account.cohort_id,account.group_id)) THEN
        RETURN jsonb_build_object('code', 'not_found'); END IF;
    IF account_tag IS NULL THEN RETURN jsonb_build_object('code', 'precondition_required'); END IF;
    IF account_tag <> format('"%s:%s"', account.id, account.account_version) THEN
        RETURN jsonb_build_object('code', 'precondition_failed'); END IF;
    IF next_action IS NULL OR next_action NOT IN ('suspend','reactivate') OR reason IS NULL
        OR reason NOT IN ('security_hold','authorization_change','lost_access','initial_activation','policy_other')
        OR request_lifetime IS NULL OR request_lifetime <= interval '0' THEN RETURN jsonb_build_object('code', 'validation_failed'); END IF;
    IF account.active <> (next_action = 'suspend') THEN RETURN jsonb_build_object('code', 'state_conflict'); END IF;
    checked_at := clock_timestamp();
    UPDATE gov.account_state_request AS r SET state = 'expired', version = r.version + 1
        WHERE (r.tenant_id,r.subject_id) = (actor.tenant_id,subject) AND r.state = 'pending' AND r.expires_at <= checked_at;
    IF EXISTS (SELECT 1 FROM gov.account_state_request AS r WHERE (r.tenant_id,r.subject_id) = (actor.tenant_id,subject)
        AND r.state = 'pending') THEN RETURN jsonb_build_object('code', 'state_conflict'); END IF;
    INSERT INTO gov.account_state_request VALUES (actor.tenant_id,gen_random_uuid(),subject,actor.user_id,
        account.program_id,account.cohort_id,account.group_id,account.account_version,account.auth_epoch,next_action,reason,
        note,NULL,'pending',checked_at + request_lifetime,1) RETURNING * INTO request;
    INSERT INTO audit.account_authority_event VALUES (actor.tenant_id,gen_random_uuid(),request.id,actor.user_id,
        'user.state_change_requested',reason,account.account_version,account.account_version,checked_at);
    RETURN int001_private.account_state_receipt(request, checked_at);
END;
$$;

CREATE FUNCTION app.int001_account_state_detail(proof text, target uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog SET timezone = 'UTC' AS $$
DECLARE actor record;
DECLARE request gov.account_state_request;
DECLARE checked_at timestamptz;
DECLARE receipt jsonb;
BEGIN
    SELECT * INTO actor FROM app.lock_int001_session(proof);
    IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
    SELECT * INTO request FROM gov.account_state_request AS r WHERE (r.tenant_id,r.id) = (actor.tenant_id,target);
    IF NOT FOUND OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,
            request.program_id,request.cohort_id,request.group_id)) THEN
        RETURN jsonb_build_object('code','not_found'); END IF;
    checked_at := clock_timestamp();
    receipt := int001_private.account_state_receipt(request, checked_at);
    IF actor.active_role = 'OrgAdmin' AND actor.user_id = request.requester_id THEN RETURN receipt; END IF;
    IF actor.active_role <> 'ExpertApprover' OR NOT actor.fresh_step_up
        OR NOT int001_private.account_state_reviewer(request, actor.user_id, actor.auth_epoch, checked_at) THEN
        RETURN jsonb_build_object('code','not_found'); END IF;
    RETURN receipt || jsonb_build_object('etag',format('"%s:%s"',request.id,request.version),'subject_ref',request.subject_id,
        'scope_ref',jsonb_strip_nulls(jsonb_build_object('program_id',request.program_id,'cohort_id',request.cohort_id,'group_id',request.group_id)),
        'request_kind','account_state','action',request.requested_action,'expires_at',request.expires_at,'reason_code',request.reason_code);
END;
$$;

CREATE FUNCTION app.int001_decide_account_state(proof text, csrf text, target uuid, request_tag text,
    outcome text, reason text, note text) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE actor record;
DECLARE request gov.account_state_request;
DECLARE account core.user_account;
DECLARE checked_at timestamptz;
DECLARE event_id uuid := gen_random_uuid();
BEGIN
    SELECT * INTO actor FROM int001_private.lock_session(proof, true, csrf);
    IF NOT FOUND THEN RETURN jsonb_build_object('code','unauthenticated'); END IF;
    IF NOT actor.csrf_valid THEN RETURN jsonb_build_object('code','csrf_rejected'); END IF;
    checked_at := clock_timestamp();
    SELECT * INTO request FROM gov.account_state_request AS r WHERE (r.tenant_id,r.id) = (actor.tenant_id,target);
    IF NOT FOUND OR actor.active_role <> 'ExpertApprover'
        OR NOT EXISTS (SELECT 1 FROM int001_private.session_scope(actor.tenant_id,actor.session_id,
            request.program_id,request.cohort_id,request.group_id))
        OR NOT int001_private.account_state_reviewer(request, actor.user_id, actor.auth_epoch, checked_at) THEN
        RETURN jsonb_build_object('code','not_found'); END IF;
    IF NOT actor.fresh_step_up THEN RETURN jsonb_build_object('code','reauth_required'); END IF;
    IF request_tag IS NULL THEN RETURN jsonb_build_object('code','precondition_required'); END IF;
    IF request_tag <> format('"%s:%s"',request.id,request.version) THEN RETURN jsonb_build_object('code','precondition_failed'); END IF;
    IF outcome IS NULL OR outcome NOT IN ('approve','reject') OR reason IS NULL OR reason !~ '^[A-Za-z0-9_.-]{1,80}$' THEN
        RETURN jsonb_build_object('code','validation_failed'); END IF;
    IF request.state <> 'pending' OR request.expires_at <= checked_at THEN RETURN jsonb_build_object('code','state_conflict'); END IF;
    SELECT * INTO STRICT account FROM core.user_account AS a WHERE (a.tenant_id,a.id) = (request.tenant_id,request.subject_id);
    IF (account.account_version,account.auth_epoch,account.program_id,account.cohort_id,account.group_id)
        IS DISTINCT FROM (request.account_version,request.account_epoch,request.program_id,request.cohort_id,request.group_id)
        OR account.active <> (request.requested_action = 'suspend') THEN RETURN jsonb_build_object('code','state_conflict'); END IF;
    IF outcome = 'approve' THEN
        IF request.requested_action = 'reactivate' AND NOT EXISTS (SELECT 1 FROM gov.role_assignment AS r
            WHERE (r.tenant_id,r.user_id) = (account.tenant_id,account.id) AND r.revoked_at IS NULL AND r.validity @> checked_at) THEN
            RETURN jsonb_build_object('code','state_conflict'); END IF;
        IF NOT app.int001_m01_invalidate_account(account.tenant_id,account.id,account.auth_epoch,
            request.requested_action = 'reactivate',event_id) THEN RETURN jsonb_build_object('code','state_conflict'); END IF;
    END IF;
    UPDATE gov.account_state_request AS r SET state = CASE WHEN outcome = 'approve' THEN 'approved' ELSE 'rejected' END,
        version = r.version + 1, decision_note = note WHERE (r.tenant_id,r.id) = (request.tenant_id,request.id) RETURNING * INTO request;
    INSERT INTO audit.account_authority_event VALUES (actor.tenant_id,event_id,request.id,actor.user_id,
        'user.state_change_decided',reason,account.account_version,account.account_version + (outcome = 'approve')::integer,checked_at);
    RETURN int001_private.account_state_receipt(request, checked_at);
END;
$$;

REVOKE ALL ON FUNCTION app.int001_request_account_state(text,text,uuid,text,text,text,text,interval),
    app.int001_account_state_detail(text,uuid), app.int001_decide_account_state(text,text,uuid,text,text,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.int001_request_account_state(text,text,uuid,text,text,text,text,interval),
    app.int001_account_state_detail(text,uuid), app.int001_decide_account_state(text,text,uuid,text,text,text,text) TO qisha_app;
RESET ROLE;
