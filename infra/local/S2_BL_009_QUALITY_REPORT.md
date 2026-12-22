# S2-BL-009 corrective-action storage foundation

Migration 023 adds private corrective-action storage after accepted migrations 001–022. The application role has no direct access. API-C-11 through C-15 remain unmounted. FR-022/FR-023 and AC-022/AC-023 remain open.

## Activation blockers

- C-06 must publish an independently authorized current decision in a durable transaction. First-cycle history alone cannot authorize C-11. Creation and replay must verify the recommendation, review cycle, effective evidence and reviewed draft, reviewer eligibility and calculation validity under the recommendation and run locks. Material correction and I-12 remain separate activation dependencies.
- R18 lists TrainingManager create, update and archive in the access matrix, while C-12/C-13 also list scoped TrainingManager reads. Keep those reads denied pending a narrow Product Owner decision. Trainer and MEOfficer updates are limited to status changes by the current owner. OrgAdmin access requires a summary projection with M11 disclosure authority.
- Commands need canonical M01 sessions and request protections, M02 exact-scope assignments and applicable step-up, eligible owners, compatible approved M04/M06 indicator versions, and M15 reasons. Missing targets must retain their measurement semantics. Overdue is derived. C-14 and C-15 require strong If-Match. C-11 uses principal-scoped replay.
- A future authorized command must persist mutation, immutable history, replay receipt and canonical M12 audit atomically. Projections require M11 authority for the current audience, scope and history. PR43 can only use the versioned indicator and valid source decision after those bindings are available.
- Release still requires independent qualified human review, including the module owner.
