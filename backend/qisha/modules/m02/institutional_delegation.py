"""External institutional trust adapter. Evidence installation stays external."""

from uuid import UUID

from psycopg.rows import tuple_row


class InstitutionalDelegationService:
    """Execute only with an externally verified, scoped institutional capability.

    The credential transaction factory uses the existing restricted M01 login.
    No default capability, issuer identity or evidence is supplied here.
    """

    def __init__(self, open_credential, capability):
        if not callable(open_credential) or not isinstance(capability, str) or not 32 <= len(capability) <= 256:
            raise ValueError("A verified external capability and credential transaction factory are required")
        self.open_credential = open_credential
        self.capability = capability

    def issue(self, *, issuance_key, expert, program, cohort, valid_from, valid_until, group=None,
              may_approve=True, may_revoke=True, reason="institutional_delegation"):
        # The institutional caller retains this key across uncertain outcomes.
        issuance_key = UUID(str(issuance_key))
        with self.open_credential() as sql, sql.cursor(row_factory=tuple_row) as cursor:
            row = cursor.execute("SELECT app.int001_institutional_delegation(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false,%s)",
                (self.capability,issuance_key,expert,program,cohort,group,valid_from,valid_until,may_approve,may_revoke,reason)).fetchone()
        return str(row[0]) if row[0] else None

    def withdraw(self, delegation, *, reason="institutional_withdrawal"):
        with self.open_credential() as sql, sql.cursor(row_factory=tuple_row) as cursor:
            row = cursor.execute("SELECT app.int001_institutional_delegation(%s,%s,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,true,%s)",
                                 (self.capability,delegation,reason)).fetchone()
        return row[0] is not None

    def issue_skill_group_review(self, *, issuance_key, expert, program, cohort, group,
                                 valid_from, valid_until, reason="institutional_delegation"):
        """Issue only through the separately provisioned exact-group R07 capability."""
        return self._skill_group_review(
            UUID(str(issuance_key)), expert, program, cohort, group, valid_from, valid_until, False, reason,
        )

    def withdraw_skill_group_review(self, delegation, *, reason="institutional_withdrawal"):
        return self._skill_group_review(
            UUID(str(delegation)), None, None, None, None, None, None, True, reason,
        ) is not None

    def issue_definition_review(self, *, issuance_key, expert, program, cohort, group, kind, operation,
                                valid_from, valid_until, reason="institutional_delegation"):
        return self._definition_review(UUID(str(issuance_key)), expert, program, cohort, group,
                                       valid_from, valid_until, False, reason, kind, operation)

    def withdraw_definition_review(self, delegation, *, kind, operation, reason="institutional_withdrawal"):
        return self._definition_review(UUID(str(delegation)), None, None, None, None,
                                       None, None, True, reason, kind, operation) is not None

    def _definition_review(self, request, expert, program, cohort, group, begins, ends, withdraw,
                           reason, kind, operation):
        with self.open_credential() as sql, sql.cursor(row_factory=tuple_row) as cursor:
            (identifier,) = cursor.execute("""
                SELECT app.int001_definition_review(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (self.capability, request, expert, program, cohort, group, begins, ends,
                  withdraw, reason, f"m04:{kind}:{operation}")).fetchone()
        return str(identifier) if identifier is not None else None

    def _skill_group_review(self, operation, expert, program, cohort, group, begins, ends, withdraw, reason):
        with self.open_credential() as sql, sql.cursor(row_factory=tuple_row) as cursor:
            (identifier,) = cursor.execute("""
                SELECT app.int001_r07_group_review(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (self.capability, operation, expert, program, cohort, group,
                  begins, ends, withdraw, reason)).fetchone()
        return str(identifier) if identifier is not None else None
