-- PR50 slice 5: the Passport's reviewed practical competency row, from M10 decisions.
-- Disposable profile only. Requires 050_m10_passport_derivation.sql and both 053_m10_competency files.
--
-- PR48's derivation is renamed and wrapped, never copied: its fail-closed batch rule (BR-072)
-- decides the measured rows unchanged, and the trainee account binding stays closed.
--
-- Row 6 is reviewed_met or reviewed_not_met from the current decision, pending_review when ratings
-- exist without one, and otherwise unassessed. It is never derived from a score (FR-033, BR-087).
-- Synthetic records appear only in the engineering verification environment, always with their
-- reason code (controlled amendment A5); anywhere else they are not shown at all.
DO $$ BEGIN IF current_setting('cluster_name',true) IS DISTINCT FROM 'qisha_f05_03_disposable' THEN RAISE EXCEPTION 'disposable cluster required'; END IF; END $$;
SET ROLE qisha_f05_03_owner;

ALTER FUNCTION passport.passport_dimension_v(uuid, uuid, uuid) RENAME TO passport_dimension_measured;

CREATE FUNCTION passport.passport_dimension_v(owner_tenant uuid, owner_program uuid, subject uuid)
RETURNS TABLE (skill_version_id uuid, ordinal integer, dimension text, status text, value jsonb,
  reason_code text, source_run_id uuid, needs_re_review boolean)
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
WITH measured AS MATERIALIZED (
 SELECT * FROM passport.passport_dimension_measured(owner_tenant, owner_program, subject)
), visible AS (
 SELECT competency.engineering_verification()
        AND EXISTS (SELECT 1 FROM defs.synthetic_tenant t WHERE t.tenant_id = owner_tenant) AS synthetic
), rated AS (
 SELECT x.skill_id, bool_or(x.synthetic) AS synthetic FROM competency.assessor_score x, visible v
  WHERE x.tenant_id = owner_tenant AND x.program_id = owner_program AND x.trainee_id = subject
    AND (v.synthetic OR NOT x.synthetic)
  GROUP BY x.skill_id
), reviewed AS (
 -- One root and one successor per decision: at most one current decision for a skill.
 SELECT r.skill_id, coalesce(d.decision, 'pending_review') AS status,
        CASE WHEN r.synthetic THEN 'SYNTHETIC_VERIFICATION' END AS reason_code, d.id AS source_ref,
        coalesce(competency.needs_re_review(owner_tenant, d.id), false) AS flagged
   FROM rated r
   LEFT JOIN competency.decision d
     ON (d.tenant_id, d.program_id, d.trainee_id, d.skill_id) = (owner_tenant, owner_program, subject, r.skill_id)
    AND NOT EXISTS (SELECT 1 FROM competency.decision n
          WHERE (n.tenant_id, n.supersedes_id) = (d.tenant_id, d.id))
)
SELECT m.skill_version_id, m.ordinal, m.dimension,
       CASE WHEN r.skill_id IS NULL THEN m.status ELSE r.status END, m.value,
       CASE WHEN r.skill_id IS NULL THEN m.reason_code ELSE r.reason_code END,
       CASE WHEN r.skill_id IS NULL THEN m.source_run_id ELSE r.source_ref END,
       CASE WHEN r.skill_id IS NULL THEN m.needs_re_review ELSE r.flagged END
  FROM measured m
  LEFT JOIN reviewed r ON r.skill_id = m.skill_version_id AND m.ordinal = 6
UNION ALL
-- A skill with practical ratings and no calculation run: nothing measured is claimed for it.
SELECT r.skill_id, f.position, f.dimension, coalesce(f.status, r.status), NULL,
       CASE WHEN f.status IS NULL THEN r.reason_code ELSE f.reason_code END,
       CASE WHEN f.status IS NULL THEN r.source_ref END,
       CASE WHEN f.status IS NULL THEN r.flagged ELSE false END
  FROM reviewed r CROSS JOIN (VALUES
   (1,'attendance','unassessed','NO_APPROVED_SOURCE'),
   (2,'completion','unassessed','NO_APPROVED_SOURCE'),
   (3,'learning_improvement','unavailable','NO_APPROVED_SOURCE'),
   (4,'threshold_attainment','unavailable','NO_APPROVED_SOURCE'),
   (5,'evidence_sufficiency','insufficient','NO_APPROVED_SOURCE'),
   (6,'reviewed_practical_competency',NULL,NULL),
   (7,'institutional_certification','external_not_recorded',NULL)) f(position,dimension,status,reason_code)
 WHERE NOT EXISTS (SELECT 1 FROM measured m WHERE m.skill_version_id = r.skill_id)
$$;
REVOKE ALL ON FUNCTION passport.passport_dimension_v(uuid, uuid, uuid) FROM PUBLIC;
RESET ROLE;
