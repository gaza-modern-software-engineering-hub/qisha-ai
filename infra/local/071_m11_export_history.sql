-- PR51: an export refusal names its report, and the export history examines only reports still shown.
-- Disposable profile only. Requires 046 and 051.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- The resource is the identifier the caller asked for, whether or not a report has it. The reference
-- is the release the report rests on, which fixes the suppression settings that applied to it, as in
-- the disclosure audit. A report of another institution has no reference here.
CREATE FUNCTION m11_private.refuse_report_export(t uuid, p_actor uuid, p_role text, p_reason text, p_report uuid)
RETURNS void LANGUAGE sql SET search_path = pg_catalog AS $$
    INSERT INTO audit.audit_event (tenant_id, id, occurred_at, event_type, actor_id, actor_role,
        resource_type, resource_id, action, outcome, reason_code, policy_version, reference)
    VALUES (t, gen_random_uuid()::text, clock_timestamp(), 'access.decision', p_actor::text, p_role,
        'R23', p_report::text, 'X', 'denied', p_reason, 'qisha-access-matrix-1.0.0',
        (SELECT s.release_id::text FROM gov.report_snapshot s WHERE (s.tenant_id, s.id) = (t, p_report)))
$$;
REVOKE ALL ON FUNCTION m11_private.refuse_report_export(uuid, uuid, text, text, uuid) FROM PUBLIC, qisha_app;

-- Each function keeps the rest of its text: only these expressions are replaced, a fixed number of times.
DO $$
DECLARE target record; body text;
BEGIN
    FOR target IN SELECT * FROM (VALUES
            ('app.m11_authorize_export(text,text,uuid,uuid,boolean)',
             'm11_private.refuse_export(actor.tenant_id,actor.user_id,actor.active_role,''X'',reason)',
             'm11_private.refuse_report_export(actor.tenant_id,actor.user_id,actor.active_role,reason,p_report)'),
            ('app.m11_commit_export(text,text,uuid,uuid,text,bytea)',
             'm11_private.refuse_export(actor.tenant_id,actor.user_id,actor.active_role,''X'',''report_withheld'')',
             'm11_private.refuse_report_export(actor.tenant_id,actor.user_id,actor.active_role,''report_withheld'',p_report)'),
            ('app.m11_list_exports(text,uuid,uuid,integer,uuid[])',
             'NOT EXISTS (SELECT 1 FROM measure.result_status_event e WHERE (e.tenant_id,e.run_id)=(r.tenant_id,r.id))',
             'm11_private.report_is_shown(s.tenant_id,s.id)')) made(name, old, new) LOOP
        body := pg_get_functiondef(target.name::regprocedure);
        IF (length(body) - length(replace(body, target.old, ''))) <> length(target.old) THEN
            RAISE EXCEPTION 'Unexpected definition of %', target.name;
        END IF;
        EXECUTE replace(body, target.old, target.new);
    END LOOP;
END $$;
RESET ROLE;
