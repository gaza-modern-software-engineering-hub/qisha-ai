"""Canonical export adapter integration on the guarded disposable authority profile."""
import os
import unittest
from contextlib import contextmanager
from uuid import uuid4


@unittest.skipUnless(os.environ.get('QISHA_BL020_PG') == '1', 'PG gated')
class AggregateExportPostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_qisha_int001_authority as authority
        authority.AuthorityFoundationTests.setUpClass()
        cls.support_class = authority.AuthorityFoundationTests

    def setUp(self):
        self.support = self.support_class('runTest')
        self.support.setUp()
        self.addCleanup(self.support.doCleanups)
        f = self.support
        self.grant, self.approval, self.request_ref = uuid4(), uuid4(), uuid4()
        self.report = 'report-' + uuid4().hex
        with f.connect() as sql:
            sql.execute("UPDATE gov.role_assignment SET role='MEOfficer',group_id=NULL WHERE tenant_id=%s AND id=%s", (f.tenant, f.role))
            sql.execute("UPDATE core.session SET step_up_expires_at=clock_timestamp()+interval '1 minute',step_up_factor_verified=true WHERE tenant_id=%s AND id=%s", (f.tenant, f.session))
            self.assignment = uuid4()
            sql.execute("""INSERT INTO core.staff_assignment
                (tenant_id,id,user_id,program_id,cohort_id,duty,validity)
                VALUES (%s,%s,%s,%s,%s,'me',tstzrange(clock_timestamp()-interval '1 minute',NULL))""",
                (f.tenant,self.assignment,f.user,f.program,f.cohort))
            self.begins, self.ends = sql.execute("SELECT clock_timestamp()-interval '1 minute',clock_timestamp()+interval '1 hour'").fetchone()
            sql.execute("""INSERT INTO gov.authority_request (tenant_id,id,kind,subject_id,requester_id,role,grant_type,program_id,cohort_id,validity,replay_digest,payload_digest,decision,request_ref,version)
                VALUES (%s,%s,'grant',%s,%s,'MEOfficer','aggregate_export',%s,%s,tstzrange(%s,%s),%s,%s,'approved',%s,2)""", (f.tenant,self.grant,f.user,f.requester,f.program,f.cohort,self.begins,self.ends,b'a'*32,b'b'*32,self.request_ref))
            sql.execute("""INSERT INTO audit.governance_authority_event (tenant_id,id,authority_id,actor_id,occurred_at,event_type,version)
                VALUES (%s,%s,%s,%s,clock_timestamp(),'grant.approved',2)""", (f.tenant,self.approval,self.grant,f.reviewer))
            sql.execute("""INSERT INTO gov.scoped_grant (tenant_id,id,subject_user_id,grant_type,program_id,cohort_id,resource,purpose_code,validity,requested_by,approved_by,reason_ref,audit_ref,grantee_role)
                VALUES (%s,%s,%s,'aggregate_export',%s,%s,'R23','AGGREGATE_EXPORT',tstzrange(%s,%s),%s,%s,%s,%s,'MEOfficer')""", (f.tenant,self.grant,f.user,f.program,f.cohort,self.begins,self.ends,f.requester,f.reviewer,self.request_ref,self.approval))
            sql.execute("""INSERT INTO gov.report_snapshot (tenant_id,id,cohort_id,report_type,calculation_run_id,state,history_epoch,projection)
                VALUES (%s,%s,%s,'cohort','run-1','withheld','e-1',jsonb_build_object('id',%s::text,'state','withheld'))""", (f.tenant,self.report,str(f.cohort),self.report))
        self.record = dict(id='export-'+uuid4().hex,tenant_id=str(f.tenant),actor_id=str(f.user),report_snapshot_id=self.report,grant_id=str(self.grant),sha256='d'*64,state='executed',data_label='SYNTHETIC L2')
        self.event = dict(action='export.executed',tenant_id=str(f.tenant),actor_id=str(f.user),export_request_id=self.record['id'],report_snapshot_id=self.report,grant_id=str(self.grant),sha256='d'*64)

    @contextmanager
    def application(self, proof):
        f = self.support
        with f.connect('qisha_app') as sql:
            sql.execute('SELECT app.bind_session(%s)', (f.proofs[f.tenant],))
            yield sql

    def adapter(self, proof=None):
        from qisha.modules.m11.export_postgres import PostgresExportCommit
        return PostgresExportCommit(open_application=self.application, session_proof=proof or self.support.session_proof)

    def test_canonical_adapter_commits_atomic_pair_and_hides_foreign_tenant(self):
        result = self.adapter()(self.record,self.event)
        self.assertEqual(result[0],self.record['id'])
        with self.application(self.support.session_proof) as sql:
            self.assertEqual(sql.execute('SELECT count(*) FROM gov.export_request').fetchone()[0],1)
            self.assertEqual(sql.execute('SELECT count(*) FROM gov.export_audit_event').fetchone()[0],1)
        with self.support.connect('qisha_app') as sql:
            sql.execute('SELECT app.bind_session(%s)', (self.support.proofs[self.support.foreign],))
            self.assertEqual(sql.execute('SELECT count(*) FROM gov.export_request WHERE id=%s', (self.record['id'],)).fetchone()[0],0)

    def test_revoked_grant_refused(self):
        f=self.support
        for mutation in ("UPDATE gov.scoped_grant SET revoked_at=clock_timestamp() WHERE id=%s",):
            with f.connect() as sql: sql.execute(mutation,(self.grant,))
            with self.assertRaises(Exception): self.adapter()(self.record,self.event)
        with f.connect() as sql:
            self.assertEqual(sql.execute('SELECT count(*) FROM gov.export_request WHERE id=%s', (self.record['id'],)).fetchone()[0],0)

    def test_tenant_only_proof_cannot_attest_actor(self):
        with self.assertRaises(Exception):
            self.adapter(self.support.proofs[self.support.tenant])(self.record,self.event)

    def test_event_mismatch_rolls_back_before_sql(self):
        with self.assertRaises(Exception): self.adapter()(self.record,{**self.event,'actor_id':str(uuid4())})
        with self.support.connect() as sql:
            self.assertEqual(sql.execute('SELECT count(*) FROM gov.export_request WHERE id=%s', (self.record['id'],)).fetchone()[0],0)

    def test_direct_writes_and_append_only_protections(self):
        self.adapter()(self.record,self.event)
        for statement in ('DELETE FROM gov.export_request','UPDATE gov.export_request SET sha256=sha256'):
            with self.assertRaises(Exception):
                with self.application(self.support.session_proof) as sql: sql.execute(statement)
            with self.assertRaises(Exception):
                with self.support.connect() as sql:
                    sql.execute('SET ROLE qisha_f05_03_owner');sql.execute(statement)

    def test_wrong_actor_refused(self):
        record = {**self.record, 'actor_id': str(self.support.requester)}
        event = {**self.event, 'actor_id': record['actor_id']}
        with self.assertRaises(Exception): self.adapter()(record,event)

    def test_expired_stepup_refused(self):
        with self.support.connect() as sql:
            sql.execute("UPDATE core.session SET step_up_expires_at=clock_timestamp()-interval '1 second' WHERE id=%s", (self.support.session,))
        with self.assertRaises(Exception): self.adapter()(self.record,self.event)

    def test_live_grant_cannot_survive_assignment_revocation(self):
        with self.support.connect() as sql:
            sql.execute("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),revocation_reason='scope_removed',version=version+1 WHERE id=%s", (self.assignment,))
        with self.assertRaises(Exception): self.adapter()(self.record,self.event)

    def test_tenant_wide_role_with_scoped_grant_and_assignment_is_valid(self):
        with self.support.connect() as sql:
            sql.execute("UPDATE gov.role_assignment SET program_id=NULL,cohort_id=NULL,group_id=NULL WHERE id=%s", (self.support.role,))
        self.assertEqual(self.adapter()(self.record,self.event)[0], self.record['id'])
