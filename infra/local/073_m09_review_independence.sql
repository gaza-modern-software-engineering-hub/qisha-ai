-- Controlled disposable profile: whoever caused a calculation does not review its draft (SOD-04,
-- W04-04 section 7.2). Requires 057, 065 and 067.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- The parties of 057, and whoever requested the calculation or a recomputation that led to it, or
-- requested or approved a correction of its data. Eligibility, assignment, the decision and the loop
-- all ask this function. NULL still means that a party is unknown.
ALTER FUNCTION decision.review_parties(uuid, text) RENAME TO drafting_and_teaching_parties;
CREATE FUNCTION decision.review_parties(t uuid, p_recommendation text) RETURNS uuid[]
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT known.parties || measure.run_requesters(t, r.run_id) || "import".correction_authors(t, run.batch_id, NULL, NULL)
    FROM decision.recommendation r
    JOIN measure.calculation_run run ON (run.tenant_id, run.id) = (r.tenant_id, r.run_id)
    CROSS JOIN LATERAL (SELECT decision.drafting_and_teaching_parties(t, r.id) AS parties) known
    WHERE (r.tenant_id, r.id) = (t, p_recommendation) AND known.parties IS NOT NULL
$$;
REVOKE ALL ON FUNCTION decision.review_parties(uuid, text) FROM PUBLIC, qisha_app;
RESET ROLE;
