-- Restricted R24 chronology for the guarded F05-03 coexistence profile.
DO $$
BEGIN
    IF current_setting('cluster_name') <> 'qisha_f05_03_disposable'
       OR current_database() <> 'qisha_f05_03_test'
       OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Use a fresh F05-03 disposable loopback cluster';
    END IF;
END;
$$;

SET ROLE qisha_f05_03_owner;

CREATE INDEX audit_event_r24_chronology
    ON audit.audit_event (tenant_id, occurred_at DESC, id DESC);

-- FORCE RLS and the current tenant bind apply to the definer. Exact source
-- joins establish scope without granting access to the underlying tables.
CREATE FUNCTION app.read_r24_audit(
    p_proof text, p_id text, p_resource_type text, p_resource_ref text, p_action text,
    p_from timestamptz, p_to timestamptz,
    p_before_time timestamptz, p_before_id text, p_limit integer
)
RETURNS TABLE (
    event_id text, occurred_at timestamptz, action text, resource_type text,
    resource_ref text, outcome text, program_id uuid, cohort_id uuid, group_id uuid
)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE
    actor record;
    event_id_format constant text := '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$';
BEGIN
    IF session_user <> 'qisha_app'
       OR p_limit IS NULL OR p_limit NOT BETWEEN 1 AND 201
       OR (p_before_time IS NULL) <> (p_before_id IS NULL)
       OR (p_id IS NOT NULL AND p_id !~ event_id_format)
       OR (p_before_id IS NOT NULL AND p_before_id !~ event_id_format)
       OR (p_from IS NOT NULL AND NOT isfinite(p_from))
       OR (p_to IS NOT NULL AND NOT isfinite(p_to))
       OR (p_before_time IS NOT NULL AND NOT isfinite(p_before_time))
       OR p_from > p_to THEN
        RETURN;
    END IF;

    SELECT * INTO actor FROM app.lock_int001_session(p_proof);
    IF NOT FOUND OR actor.active_role NOT IN (
        'OrgAdmin', 'TrainingManager', 'MEOfficer', 'ExpertApprover'
    ) THEN
        RETURN;
    END IF;

    -- Project only scoped triage command metadata. Text-view events and
    -- protected references remain outside the chronology projection.
    RETURN QUERY
    WITH bindings AS MATERIALIZED (
        SELECT b.program_id, b.cohort_id, b.group_id
        FROM app.int001_session_bindings(p_proof) AS b
    ), assignments AS MATERIALIZED (
        SELECT a.program_id, a.cohort_id, a.group_id, a.duty
        FROM app.int001_staff_assignments(p_proof) AS a
        WHERE (a.tenant_id, a.user_id) = (actor.tenant_id, actor.user_id)
    )
    SELECT e.id, e.occurred_at, e.action, e.resource_type, source.public_ref,
           CASE WHEN e.outcome = 'denied' THEN 'denied' ELSE 'allowed' END,
           source.program_id, source.cohort_id, NULL::uuid
    FROM audit.audit_event AS e
    CROSS JOIN LATERAL (
        SELECT b.program_id, b.cohort_id, 'me'::text AS duty,
               CASE WHEN e.outcome = 'succeeded' THEN b.id::text END AS public_ref
        FROM "import".import_batch AS b
        WHERE b.tenant_id = e.tenant_id
          AND b.id = CASE WHEN e.resource_id ~ event_id_format THEN e.resource_id::uuid END
          AND e.resource_type = 'R10'
          AND e.action = e.event_type
          AND e.actor_role = 'MEOfficer'
          AND (
              (e.outcome = 'succeeded' AND e.event_type IN (
                  'import.batch_created', 'import.validation_started', 'import.commit_requested',
                  'import.staged', 'import.rejected', 'import.reimport_identical',
                  'import.discarded', 'import.validated', 'import.committed'
              ))
              OR (e.outcome = 'failed' AND e.event_type IN (
                  'import.commit_failed', 'import.validation_failed'
              ))
              OR (e.outcome = 'denied' AND e.event_type = 'import.denied')
          )

        UNION ALL

        SELECT r.program_id, r.cohort_id, 'manager'::text, NULL::text
        FROM decision.review_coordination_command AS c
        JOIN decision.recommendation AS r
          ON (r.tenant_id, r.id) = (c.tenant_id, c.recommendation_id)
        WHERE (c.tenant_id, c.audit_event_id) = (e.tenant_id, e.id)
          AND e.resource_id = c.recommendation_id
          AND e.actor_id = c.actor_id::text
          AND e.actor_role = 'TrainingManager'
          AND e.outcome = 'succeeded'
          AND e.resource_type = 'R16'
          AND (c.operation, e.event_type, e.action) IN (
              ('API-C-05', 'review.assigned', 'U'), ('API-C-07', 'escalation.raised', 'C')
          )

        UNION ALL

        SELECT q.program_id, q.cohort_id, 'me'::text, NULL::text
        FROM "import".quarantine_escalation AS q
        WHERE (q.tenant_id, q.audit_id) = (e.tenant_id, e.id)
          AND e.resource_id = q.case_id::text
          AND e.actor_id = q.actor_id::text
          AND e.actor_role = 'MEOfficer'
          AND (e.resource_type, e.event_type, e.action, e.outcome)
              = ('R11', 'quarantine.escalated', 'U', 'succeeded')
        UNION ALL

        SELECT f.program_id, f.cohort_id, 'me'::text, NULL::text
        FROM decision.triage_label AS l
        JOIN decision.feedback_response AS f
          ON (f.tenant_id, f.id) = (l.tenant_id, l.response_id)
        WHERE l.tenant_id = e.tenant_id
          AND l.id = CASE WHEN e.after_reference ~ event_id_format THEN e.after_reference::uuid END
          AND e.resource_id = l.response_id::text
          AND e.actor_id = l.classifier_id::text
          AND e.actor_role = 'MEOfficer'
          AND f.redaction_status = 'redacted'
          AND f.response_state = 'responded'
          AND (e.resource_type, e.event_type, e.action, e.outcome)
              = ('R15', 'triage.labelled', 'C', 'succeeded')
    ) AS source
    WHERE e.tenant_id = actor.tenant_id
      AND e.id ~ event_id_format
      AND isfinite(e.occurred_at)
      AND (p_id IS NULL OR e.id = p_id)
      AND (p_resource_type IS NULL OR e.resource_type = p_resource_type)
      AND (p_resource_ref IS NULL OR source.public_ref = p_resource_ref)
      AND (p_action IS NULL OR e.action = p_action)
      AND (p_from IS NULL OR e.occurred_at >= p_from)
      AND (p_to IS NULL OR e.occurred_at <= p_to)
      AND (p_before_time IS NULL OR (e.occurred_at, e.id) < (p_before_time, p_before_id))
      AND (
          (actor.active_role = 'OrgAdmin' AND EXISTS (
              SELECT 1 FROM bindings AS b
              WHERE b.program_id IS NULL AND b.cohort_id IS NULL AND b.group_id IS NULL
          ))
          OR (
              (actor.active_role, source.duty) IN (
                  ('TrainingManager', 'manager'), ('MEOfficer', 'me')
              )
              AND EXISTS (
                  SELECT 1 FROM bindings AS b
                  WHERE (b.program_id IS NULL OR b.program_id = source.program_id)
                    AND (b.cohort_id IS NULL OR b.cohort_id = source.cohort_id)
                    AND b.group_id IS NULL
              )
              AND EXISTS (
                  SELECT 1 FROM assignments AS a
                  WHERE (a.program_id, a.cohort_id, a.duty)
                      = (source.program_id, source.cohort_id, source.duty)
                    AND a.group_id IS NULL
              )
          )
      )
    ORDER BY e.occurred_at DESC, e.id DESC
    LIMIT p_limit;
END;
$$;

REVOKE ALL ON FUNCTION app.read_r24_audit(
    text, text, text, text, text, timestamptz, timestamptz, timestamptz, text, integer
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.read_r24_audit(
    text, text, text, text, text, timestamptz, timestamptz, timestamptz, text, integer
) TO qisha_app;

RESET ROLE;
