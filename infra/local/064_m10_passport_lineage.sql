-- PR51: what the Passport and the competency decisions do with recorded lineage (BR-072, FR-021).
-- Disposable profile only. Requires 053, 059, 062 and 063.
--
-- 1. passport_dimension_measured succeeds PR48's derivation (050, renamed by 059). A correction is
--    recorded inside one batch, so the last run of that batch already carries the corrected value
--    and stays flagged. The rule for another batch stays fail-closed. It gains one exclusion:
--    3. both batches pin the same scope, roster, definition versions and distinct pre and post
--       occurrences, neither is in raw units, and both commits are recorded with every row
--       attributed to the frozen roster; the shown batch was committed later; and for this trainee
--       it holds only post rows while the other holds only pre rows.
--    The later post result is then right either way: no earlier row competes with it, and an import
--    that came before it cannot have been meant to correct it. Improvement stays unavailable,
--    because no run covers both batches.
--    A pre import after a post import, a second cycle with new occurrences, any shared occasion and
--    any batch without a commit record stay withheld. No contract lets a request record what such
--    an import is meant to be.
-- 2. A competency decision is flagged when a source record of the trainee and skill was corrected
--    after it. The decision itself never changes.
DO $$ BEGIN
    IF current_setting('cluster_name', true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN
        RAISE EXCEPTION 'Disposable cluster required';
    END IF;
END $$;
SET ROLE qisha_f05_03_owner;

-- Beyond this many batches that can bear on one trainee, the read withholds instead of comparing.
CREATE FUNCTION passport.batch_limit() RETURNS bigint
LANGUAGE sql IMMUTABLE SET search_path = pg_catalog AS $$ SELECT 200::bigint $$;
REVOKE ALL ON FUNCTION passport.batch_limit() FROM PUBLIC;

CREATE OR REPLACE FUNCTION passport.passport_dimension_measured(owner_tenant uuid, owner_program uuid, subject uuid)
RETURNS TABLE (skill_version_id uuid, ordinal integer, dimension text, status text, value jsonb,
  reason_code text, source_run_id uuid, needs_re_review boolean)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
WITH run AS (
 SELECT r.tenant_id, r.program_id, r.batch_id, r.id, r.finished_at,
        r.snapshot_payload, r.snapshot_payload::jsonb AS m,
        encode(sha256(convert_to(r.snapshot_payload,'UTF8')),'hex') = r.input_manifest_sha256 AS intact,
        EXISTS (SELECT 1 FROM measure.result_status_event e
                 WHERE (e.tenant_id,e.run_id) = (r.tenant_id,r.id)) AS stale,
        row_number() OVER (PARTITION BY r.batch_id
                           ORDER BY r.finished_at DESC,r.id DESC) = 1 AS is_last
   FROM measure.calculation_run r
   JOIN core.roster_version roster ON (roster.tenant_id,roster.program_id,roster.id)
        = (r.tenant_id,r.program_id,r.roster_version_id) AND roster.frozen_at IS NOT NULL
   JOIN core.roster_membership member ON (member.tenant_id,member.program_id,member.roster_id)
        = (r.tenant_id,r.program_id,r.roster_version_id) AND member.eligible
   JOIN "import".import_batch batch ON (batch.tenant_id,batch.id) = (r.tenant_id,r.batch_id)
        AND batch.state = 'committed'
  WHERE r.tenant_id = owner_tenant AND r.program_id = owner_program AND member.trainee_id = subject
), judged AS (
 SELECT run.*, skill.id AS skill_id, skill.namespace, skill.code,
        e.pre, e.pre_reason, e.post, e.post_reason, e.low, e.high,
        e.target, e.target_reason, run.intact AND e.supported AS usable,
        passport.manifest_field(run.m,'eligible')->1 ? subject::text AS eligible
   FROM run
   CROSS JOIN LATERAL (SELECT passport.manifest_field(passport.manifest_field(
        passport.manifest_field(run.m,'versions'),'definitions'),'skills') AS reference) pinned
   JOIN defs.skill_version skill ON skill.tenant_id = run.tenant_id AND skill.program_id = run.program_id
        AND skill.kind = 'skills' AND skill.status IN ('approved','retired')
        AND skill.id::text = passport.manifest_field(pinned.reference,'id') #>> '{}'
        AND skill.content_sha256 = passport.manifest_field(pinned.reference,'sha256') #>> '{}'
   CROSS JOIN LATERAL passport.member_evidence(run.snapshot_payload,subject::text) e
), measured AS (
 SELECT j.*, d.*
   FROM judged j CROSS JOIN LATERAL (
    SELECT j.usable AND j.eligible AS sound,
           CASE WHEN NOT j.usable THEN 'CALCULATION_FAILED'
                WHEN NOT j.eligible THEN 'EX-NOT-ELIGIBLE' END AS run_reason
   ) state CROSS JOIN LATERAL (VALUES
    (3,'learning_improvement',
     CASE WHEN state.sound AND j.pre IS NOT NULL AND j.post IS NOT NULL THEN 'available' ELSE 'unavailable' END,
     CASE WHEN state.sound AND j.pre IS NOT NULL AND j.post IS NOT NULL
          THEN passport.exact_pp(100 * (j.post - j.pre), j.high - j.low) END,
     coalesce(state.run_reason,j.post_reason,j.pre_reason)),
    (4,'threshold_attainment',
     CASE WHEN NOT state.sound OR j.target_reason IS NOT NULL OR j.post IS NULL THEN 'unavailable'
          WHEN 100 * (j.post - j.low) >= j.target * (j.high - j.low) THEN 'attained'
          ELSE 'not_attained' END,
     NULL,
     coalesce(state.run_reason,j.post_reason,j.target_reason)),
    (5,'evidence_sufficiency',
     CASE WHEN NOT state.sound THEN 'insufficient'
          WHEN j.post IS NOT NULL AND j.target_reason IS NULL THEN 'sufficient'
          WHEN j.post IS NOT NULL OR j.pre IS NOT NULL THEN 'partial'
          ELSE 'insufficient' END,
     NULL,
     coalesce(state.run_reason,j.post_reason,j.target_reason))
   ) d(position,dimension,status,value,reason_code)
), compared AS (
 SELECT c.batch_id, c.skill_id, c.position, bool_or(c.previous <> c.result) AS changed
   FROM (SELECT v.*, lag(v.result) OVER (PARTITION BY v.batch_id,v.skill_id,v.position
                                         ORDER BY v.finished_at,v.id) AS previous
           FROM (SELECT e.*, jsonb_build_array(e.status,e.value,e.reason_code) AS result
                   FROM measured e WHERE e.usable) v) c
  GROUP BY c.batch_id, c.skill_id, c.position
), bearing AS (
 SELECT batch.id, skill.namespace, skill.code, tool.namespace AS tool_namespace, tool.code AS tool_code,
        batch.destination->>'measurement_mode' IS NOT DISTINCT FROM 'raw_units' AS raw,
        nullif(array_remove(ARRAY[batch.destination#>>'{validation,occurrences,pre}',
          batch.destination#>>'{validation,occurrences,post}'],NULL),'{}') AS occurrences,
        batch.destination->'scope' AS scope, batch.destination->'versions' AS versions,
        batch.destination#>'{validation,occurrences}' AS occasions_of,
        recorded.commit_seq, recorded.attributed, own_rows.occasions
   FROM "import".import_batch batch
   LEFT JOIN "import".batch_commit recorded
     ON (recorded.tenant_id,recorded.batch_id) = (batch.tenant_id,batch.id)
   LEFT JOIN "import".batch_commit_member own_rows
     ON (own_rows.tenant_id,own_rows.batch_id,own_rows.trainee_id) = (batch.tenant_id,batch.id,subject::text)
   LEFT JOIN defs.skill_version skill ON skill.tenant_id = batch.tenant_id
        AND skill.program_id = batch.program_id AND skill.kind = 'skills'
        AND skill.id::text = batch.destination#>>'{versions,skills,id}'
   LEFT JOIN defs.skill_version tool ON tool.tenant_id = batch.tenant_id
        AND tool.program_id = batch.program_id AND tool.kind = 'instruments'
        AND tool.id::text = batch.destination#>>'{versions,instruments,id}'
  WHERE batch.tenant_id = owner_tenant AND batch.program_id = owner_program AND batch.state = 'committed'
    -- Only a known roster without this trainee proves that the batch is about other people.
    AND NOT EXISTS (
     SELECT 1 FROM core.roster_version roster
      WHERE roster.tenant_id = owner_tenant AND roster.program_id = owner_program
        AND roster.id::text = batch.destination#>>'{scope,roster_version_id}'
        AND NOT EXISTS (SELECT 1 FROM core.roster_membership member
         WHERE (member.tenant_id,member.program_id,member.roster_id)
             = (roster.tenant_id,roster.program_id,roster.id) AND member.trainee_id = subject))
), chosen AS (
 SELECT DISTINCT ON (e.skill_id,e.position) e.*, coalesce(c.changed,false) AS changed,
        -- An unknown skill, instrument or occurrence makes the comparison null, which is no proof.
        crowd.batches > passport.batch_limit() AS crowded,
        CASE WHEN crowd.batches > passport.batch_limit() THEN true ELSE
        EXISTS (SELECT 1 FROM bearing b LEFT JOIN bearing own ON own.id = e.batch_id
                 WHERE b.id <> e.batch_id AND ((
                  (b.raw OR (b.namespace,b.code) <> (e.namespace,e.code))
                  AND (b.tool_namespace,b.tool_code) <> (own.tool_namespace,own.tool_code)
                  AND NOT b.occurrences && own.occurrences)
                  -- The recorded pre and post split described above.
                  OR (NOT b.raw AND NOT own.raw AND b.scope = own.scope AND b.versions = own.versions
                   AND b.occasions_of = own.occasions_of
                   AND own.occasions_of->>'pre' <> own.occasions_of->>'post'
                   AND b.attributed AND own.attributed AND own.commit_seq > b.commit_seq
                   AND own.occasions = ARRAY['post'] AND b.occasions = ARRAY['pre'])
                 ) IS NOT TRUE) END AS contested
   FROM measured e CROSS JOIN (SELECT count(*) AS batches FROM bearing) crowd
   LEFT JOIN compared c ON (c.batch_id,c.skill_id,c.position) = (e.batch_id,e.skill_id,e.position)
  WHERE e.is_last
  -- At most one batch of a skill version can be uncontested: the last of a recorded split. It must
  -- win over a recomputation of the earlier batch, which finishes later.
  ORDER BY e.skill_id,e.position,contested,e.finished_at DESC,e.id DESC
)
SELECT c.skill_id, c.position, c.dimension,
       CASE WHEN NOT held THEN c.status WHEN c.position = 5 THEN 'insufficient' ELSE 'unavailable' END,
       CASE WHEN NOT held THEN c.value END,
       CASE WHEN c.crowded AND NOT c.stale THEN 'COMPARISON_LIMIT' WHEN held THEN 'stale' ELSE c.reason_code END,
       CASE WHEN NOT c.contested THEN c.id END,
       -- The limit says nothing about a change of this trainee's evidence.
       c.stale OR c.contested AND NOT c.crowded OR c.changed
  FROM chosen c CROSS JOIN LATERAL (SELECT c.stale OR c.contested AS held) release
UNION ALL
SELECT c.skill_id, f.position, f.dimension, f.status,
       NULL, f.reason_code, NULL, false
  FROM chosen c CROSS JOIN (VALUES
   (1,'attendance','unassessed','NO_APPROVED_SOURCE'),
   (2,'completion','unassessed','NO_APPROVED_SOURCE'),
   (6,'reviewed_practical_competency','unassessed',NULL),
   (7,'institutional_certification','external_not_recorded',NULL)) f(position,dimension,status,reason_code)
 WHERE c.position = 3
$$;

-- Whether two skill versions are the same skill. An unknown one may be, so it counts as the same.
CREATE FUNCTION competency.same_skill(t uuid, p_skill uuid, p_other uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT p_other IS NULL OR p_skill = p_other OR NOT EXISTS (
        SELECT 1 FROM defs.skill_version a, defs.skill_version b
        WHERE (a.tenant_id, a.id) = (t, p_skill) AND (b.tenant_id, b.id) = (t, p_other)
          AND (a.namespace, a.code) <> (b.namespace, b.code))
$$;

-- Whether a correction for this trainee and skill bears on a competency decision (API-I-17: such a
-- correction needs the ExpertApprover).
CREATE FUNCTION competency.correction_impact(t uuid, p_program uuid, p_trainee uuid, p_skill uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT EXISTS (SELECT 1 FROM competency.decision d
        WHERE (d.tenant_id, d.program_id, d.trainee_id) = (t, p_program, p_trainee)
          AND competency.same_skill(t, d.skill_id, p_skill))
$$;

-- Everyone who ever trained this trainee's cohorts, or rated the trainee on this skill. A person who
-- did either may not decide a correction that bears on the competency decision (SOD-05). A roster
-- that shows no membership proves nothing, so it adds an unknown party.
CREATE FUNCTION competency.correction_parties(t uuid, p_program uuid, p_trainee uuid, p_skill uuid) RETURNS uuid[]
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE parties uuid[]; known boolean;
BEGIN
    INSERT INTO competency.read_context VALUES (pg_backend_pid(), txid_current(), t) ON CONFLICT DO NOTHING;
    known := EXISTS (SELECT 1 FROM core.roster_membership m
                     JOIN core.roster_version r ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
                     WHERE (m.tenant_id, m.program_id, m.trainee_id) = (t, p_program, p_trainee));
    parties := ARRAY(
        SELECT a.user_id FROM core.roster_membership m
        JOIN core.roster_version r ON (r.tenant_id, r.program_id, r.id) = (m.tenant_id, m.program_id, m.roster_id)
        JOIN core.staff_assignment a
          ON (a.tenant_id, a.program_id, a.cohort_id, a.duty) = (r.tenant_id, r.program_id, r.cohort_id, 'trainer')
        WHERE (m.tenant_id, m.program_id, m.trainee_id) = (t, p_program, p_trainee)
        UNION SELECT x.assessor_id FROM competency.assessor_score x
        WHERE (x.tenant_id, x.program_id, x.trainee_id) = (t, p_program, p_trainee)
          AND competency.same_skill(t, x.skill_id, p_skill));
    DELETE FROM competency.read_context WHERE backend = pg_backend_pid() AND transaction_id = txid_current();
    RETURN CASE WHEN known THEN parties ELSE array_append(parties, NULL) END;
END $$;

ALTER FUNCTION competency.needs_re_review(uuid, uuid) RENAME TO needs_re_review_by_scores;
CREATE FUNCTION competency.needs_re_review(p_tenant uuid, p_decision uuid) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path = pg_catalog AS $$
    SELECT competency.needs_re_review_by_scores(p_tenant, p_decision) OR EXISTS (
        SELECT 1 FROM competency.decision d
        JOIN measure.observation_version v ON (v.tenant_id, v.trainee_id) = (d.tenant_id, d.trainee_id)
        WHERE (d.tenant_id, d.id) = (p_tenant, p_decision) AND v.recorded_at > d.decided_at
          AND competency.same_skill(p_tenant, d.skill_id, v.skill_version_id))
$$;
REVOKE ALL ON FUNCTION competency.same_skill(uuid, uuid, uuid), competency.correction_parties(uuid, uuid, uuid, uuid),
    competency.correction_impact(uuid, uuid, uuid, uuid), competency.needs_re_review(uuid, uuid)
    FROM PUBLIC, qisha_app;

-- What a trainee's answers say about their data. Institutional only on positive evidence, a rubric
-- activation by the maintainer; a tenant that nobody registered or activated stays synthetic.
CREATE FUNCTION app.m10_synthetic_label() RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF session_user <> 'qisha_app' THEN RAISE EXCEPTION 'application role required' USING ERRCODE = '42501'; END IF;
    RETURN competency.engineering_verification()
        OR EXISTS (SELECT 1 FROM defs.synthetic_tenant s WHERE s.tenant_id = app.current_tenant())
        OR NOT EXISTS (SELECT 1 FROM defs.rubric_activation a WHERE a.tenant_id = app.current_tenant());
END;
$$;
REVOKE ALL ON FUNCTION app.m10_synthetic_label() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.m10_synthetic_label() TO qisha_app;
RESET ROLE;
