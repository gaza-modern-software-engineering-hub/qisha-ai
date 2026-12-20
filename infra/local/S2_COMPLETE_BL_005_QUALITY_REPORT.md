# S2-COMPLETE-BL-005 Quality Report

## Scope

- Authorized E/K/V/A completeness is shown only in `denominators` as CountCells.
- Pair coverage K/E, evidence coverage V/E and canonical `attainment_pct` A/V are separate exact percentage metrics with server-rounded half-up display and Arabic/English numeric parity.
- `missing_or_insufficient` is E-V and releases only under the same proof and floor/complement rules.
- Small cells withhold individually; unsafe complements and boundary cases that would pin a withheld cell exactly hold the containing projection before proof is consulted.
- Complete data releases under affirmative proof; definitional-zero `unavailable` is distinct only under affirmative proof, otherwise the fixed withheld state applies.

## API-M-02/03/04

- `backend/qisha/modules/m06/metrics_http.py` implements the read-only list, detail and metrics routes.
- `backend/qisha/composition.py:create_metrics_profile` wires the surface only from complete trusted bindings and refuses missing service, principal resolver, permit, proof key or disclosure proof.
- Authorization uses an explicit R13 READ resource/action/scope object and is rechecked against the actual run cohort.
- List filters and pagination are resolved after tenant/cohort scope; unproved cursor validity, filter membership, malformed-record presence, items, count and metadata are indistinguishable behind the fixed withheld list response.
- Detail requires and uses a closed projection with cohort/skill context, typed temporal state and result status, period, roster/definitions/instrument version references, nonempty source references and the complete closed BR-045 exclusion-code catalogue; raw hashes, paths, input digests and unrelated service fields are not released.
- Metrics include proof-bound scoped result context (run, cohort, skill, period, typed result status and temporal state); contradictory or non-result statuses do not release an available MetricSet. List, detail and metrics require affirmative M11 history-aware proof bound to tenant/cohort/run and an HMAC digest of the exact composition/payload. Unproved, cross-scope and nonexistent detail/metrics requests receive uniform denial.
- Responses are `no-store`, carry no ETag, and use Arabic/English error messages and metric labels/display text.

## Binder obligations and gates

- The production binder must supply the current-session principal resolver, canonical R13 permit, tenant/cohort-scoped calculation-run service, secret proof key and M11 history-aware proof backed by the released-cell ledger/history epoch.
- Persistent calculation-run storage and the production identity/credential binder remain deployment gates; this checkpoint does not invent a run store or claim production exposure.
- Local evidence is preliminary Python 3.12.3. Python 3.14.10 reference verification on Windows and human review by two independent qualified reviewers, one being the module owner, remain required.
