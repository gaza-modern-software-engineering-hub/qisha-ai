-- Read-only preflight for migrations 025 to 027, 041, 043 and 044. Run with psql -qAt before and
-- after the upgrade, as a role that may read every tenant. Each output row is
-- tenant | category | identifier, and names history that the new commands can
-- never use. The upgrade keeps these rows and assigns them no authority.
--
-- review_without_publication: the review has no verified identity, evidence
--   binding or audit. It stays historical and cannot support an action.
-- drafter_without_account: independence from the drafter cannot be verified, so
--   C-06 refuses the draft until the drafter has an account and an approved
--   identity binding. Never create either only to clear this row.
-- party_without_binding: the account drafted the rule or taught the cohort in its
--   evidence period, and no verified person was ever recorded for it. C-06 and
--   C-11 refuse until the institution files an approved binding, which is also
--   possible for a suspended account and does not reactivate it.
-- cohort_without_finite_period: the evidence period is unknown, so its trainers
--   cannot be determined and C-06 and C-11 refuse.
-- requester_without_provenance: nothing recorded who requested the draft, so its
--   independence cannot be proved and C-06, C-10 and C-11 refuse it for good.
--   Generate a new draft. Never add a requester afterwards.
\set ON_ERROR_STOP on
BEGIN TRANSACTION READ ONLY;
-- Fail instead of reporting a clean result when row security would hide rows.
SET LOCAL row_security = off;

SELECT to_regclass('decision.review_publication') IS NOT NULL AS has_publications \gset
\if :has_publications
SELECT r.tenant_id, 'review_without_publication', r.id
FROM decision.review r
WHERE NOT EXISTS (
    SELECT 1 FROM decision.review_publication p WHERE (p.tenant_id, p.review_id) = (r.tenant_id, r.id)
)
ORDER BY r.tenant_id, r.id;
\else
SELECT r.tenant_id, 'review_without_publication', r.id
FROM decision.review r
ORDER BY r.tenant_id, r.id;
\endif

SELECT r.tenant_id, 'drafter_without_account', r.id
FROM decision.recommendation r
JOIN decision.recommendation_rule_version rule ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
WHERE r.state IN ('draft', 'pending_review')
  AND NOT EXISTS (
      SELECT 1 FROM core.user_account account
      WHERE (account.tenant_id, account.id) = (rule.tenant_id, rule.drafter_id)
  )
  AND NOT EXISTS (
      SELECT 1 FROM decision.review review
      WHERE (review.tenant_id, review.recommendation_id) = (r.tenant_id, r.id)
  )
ORDER BY r.tenant_id, r.id;

-- Drafts that can still reach C-06 or C-11 depend on every party below.
SELECT to_regclass('int001_private.identity_staff_binding_event') IS NOT NULL AS has_bindings \gset
\if :has_publications
\set published 'EXISTS (SELECT 1 FROM decision.review_publication p WHERE (p.tenant_id, p.review_id) = (review.tenant_id, review.id))'
\else
\set published false
\endif
\if :has_bindings
\set bound 'EXISTS (SELECT 1 FROM int001_private.identity_staff_binding_event b WHERE (b.tenant_id, b.account_id) = (party.tenant_id, party.account_id))'
\else
\set bound false
\endif

WITH usable AS (
    SELECT r.tenant_id, r.program_id, r.cohort_id, rule.drafter_id
    FROM decision.recommendation r
    JOIN decision.recommendation_rule_version rule ON (rule.tenant_id, rule.id) = (r.tenant_id, r.rule_id)
    WHERE r.state IN ('draft', 'pending_review')
      AND NOT EXISTS (
          SELECT 1 FROM decision.review review
          WHERE (review.tenant_id, review.recommendation_id) = (r.tenant_id, r.id) AND NOT :published
      )
), evidence AS (
    SELECT DISTINCT c.tenant_id, c.program_id, c.id AS cohort_id,
           tstzrange(lower(c.period)::timestamp AT TIME ZONE 'UTC', upper(c.period)::timestamp AT TIME ZONE 'UTC') AS period
    FROM usable JOIN core.cohort c ON (c.tenant_id, c.program_id, c.id) = (usable.tenant_id, usable.program_id, usable.cohort_id)
    WHERE isfinite(lower(c.period)) AND isfinite(upper(c.period))
), party AS (
    SELECT usable.tenant_id, account.id AS account_id
    FROM usable JOIN core.user_account account ON (account.tenant_id, account.id) = (usable.tenant_id, usable.drafter_id)
    UNION
    SELECT a.tenant_id, a.user_id
    FROM evidence e JOIN core.staff_assignment a
      ON (a.tenant_id, a.program_id, a.cohort_id, a.duty) = (e.tenant_id, e.program_id, e.cohort_id, 'trainer')
    WHERE (a.validity && e.period
           AND (a.revoked_at IS NULL OR a.revoked_at > greatest(lower(a.validity), lower(e.period))))
       OR (a.validity @> clock_timestamp() AND a.revoked_at IS NULL)
)
SELECT party.tenant_id, 'party_without_binding', party.account_id
FROM party WHERE NOT :bound
ORDER BY party.tenant_id, party.account_id;

SELECT to_regclass('decision.recommendation_generation') IS NOT NULL AS has_generations \gset
\if :has_generations
\set requested 'EXISTS (SELECT 1 FROM decision.recommendation_generation g WHERE (g.tenant_id, g.recommendation_id) = (r.tenant_id, r.id))'
\else
\set requested false
\endif
SELECT r.tenant_id, 'requester_without_provenance', r.id
FROM decision.recommendation r
WHERE r.state IN ('draft', 'pending_review') AND NOT :requested
  AND NOT EXISTS (
      SELECT 1 FROM decision.review review
      WHERE (review.tenant_id, review.recommendation_id) = (r.tenant_id, r.id) AND NOT :published
  )
ORDER BY r.tenant_id, r.id;

SELECT DISTINCT c.tenant_id, 'cohort_without_finite_period', c.id
FROM decision.recommendation r
JOIN core.cohort c ON (c.tenant_id, c.program_id, c.id) = (r.tenant_id, r.program_id, r.cohort_id)
WHERE r.state IN ('draft', 'pending_review')
  AND (isfinite(lower(c.period)) AND isfinite(upper(c.period))) IS NOT TRUE
  AND NOT EXISTS (
      SELECT 1 FROM decision.review review
      WHERE (review.tenant_id, review.recommendation_id) = (r.tenant_id, r.id) AND NOT :published
  )
ORDER BY c.tenant_id, c.id;
COMMIT;
