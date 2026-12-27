"""Actual independently approved cohort definitions and two-group source producer."""
import hashlib
import io
import json
import os
import unittest
from contextlib import contextmanager
from datetime import datetime,date,timedelta,timezone
from fractions import Fraction
from uuid import uuid4


@unittest.skipUnless(os.getenv("QISHA_BL025_POSTGRES")=="1","requires controlled Imports profile")
class AggregateCommandPostgresTests(unittest.TestCase):
    def test_two_group_approved_producer_command_replay_and_revocation(self):
        self._exercise_two_group_source(raw_only=False)

    def test_raw_two_group_producer_reproduce_receipt_replay_and_revocation(self):
        self._exercise_two_group_source(raw_only=True)

    def _exercise_two_group_source(self, *, raw_only, after_sources=None, evidence=None, later_run=None):
        # later_run makes the second source a later measurement of the first group and roster.
        import psycopg
        from psycopg.types.json import Jsonb
        import test_s1_bl_004_snapshot as definitions
        import test_s1_bl_004_skill_definitions as skill_support
        import test_s1_bl_004_skill_definitions_red as contracts
        from qisha.composition import create_postgres_aggregate_app
        from qisha.modules.m06.snapshot import create_committed_run
        from qisha.modules.m06.provenance_postgres import save_run, load_run
        from qisha.modules.m06.provenance import reproduce
        from qisha.modules.m06.aggregation_postgres import _verified_evidence
        from qisha.modules.m02.ports import read_postgres_aggregate_inputs

        contracts.PostgresSkillDefinitionHTTPContracts.setUpClass()
        case=definitions.DatabaseLifecycleTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        client=case.client
        expert=client.step_up(client.reviewer)
        me=client.step_up(client.sign_in("me"))
        tool=definitions.instrument()
        if raw_only:
            tool.pop("scale_l")
            tool.pop("scale_u")
            tool["raw_unit"]="seconds"
        if not raw_only:
            path,tag,skill=case.draft_and_submit("skills",skill_support.DRAFT["content"])
            client.expect(200,client.approve(path,expert,tag))
        path,tag,instrument=case.draft_and_submit("instruments",tool)
        client.expect(200,case.decide(path,"approve",expert,tag))
        target,mapping=None,None
        if not raw_only:
            refs={"skill_version_id":skill,"instrument_version_id":instrument}
            path,tag,mapping=case.draft_and_submit("skill-maps",dict(refs,coverage_threshold=100,
                items=[{"item_version_id":tool["items"][0]["item_version_id"],"weight":"1"}]))
            client.expect(200,case.decide(path,"approve",expert,tag))
            path,tag,target=case.draft_and_submit("targets",dict(refs,map_version_id=mapping,value=80,
                valid_from="2020-01-01",valid_until="2040-01-01",
                applicability={"universal":True,"assertions":{}}))
            client.expect(200,case.decide(path,"approve",expert,tag))
        path,tag,policy=case.draft_and_submit("attempt-policies",dict(instrument_version_id=instrument,selection_rule="first_valid"),me)
        case.grant("attempt-policies","approve",group=None)
        client.expect(200,case.decide(path,"approve",expert,tag,note="Independent synthetic policy review."))
        handler=client.make_handler()
        headers={"Cookie":"__Host-qisha_session="+me.identifier}
        tenant,program,cohort=client.tenant_id,client.program_id,client.cohort_id
        occurrences={"pre":str(uuid4()),"post":str(uuid4())}
        observed=[(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat()]*2
        if later_run is not None:
            observed[1]=later_run.isoformat()
        requests=[]
        components=[]
        template=str(uuid4())
        template_content={"synthetic_fixture":True}
        template_digest=hashlib.sha256(json.dumps(template_content).encode()).hexdigest()
        from qisha.modules.m02.ports import bind_postgres_import_request, postgres_current_session
        from qisha.modules.m03.cohort_staff_postgres import PostgresStaffAssignmentReader
        from qisha.modules.m05.storage import Store
        from qisha.modules.m05.composition import make_validate_rows
        from qisha.modules.m05.worker import perform
        from qisha.modules.m06.ports import ingest_committed
        from qisha.modules.m12.ports import append_import_event
        from qisha.modules.m15.numbers import parse_number
        with client.fixture.connect() as db:
            db.execute("INSERT INTO defs.import_template_version VALUES(%s,%s,'T-08',%s,%s,'approved')",
                       (tenant,template,Jsonb(template_content),template_digest))
            for group in (client.fixture.group,client.fixture.other_group):
                # Synthetic actual M03 group facts; a cohort fact is not a wildcard.
                db.execute("""INSERT INTO core.staff_assignment
                    (tenant_id,id,user_id,program_id,cohort_id,group_id,duty,validity)
                    VALUES(%s,%s,%s,%s,%s,%s,'me',tstzrange(clock_timestamp()-interval '1 minute',NULL))""",
                    (tenant,uuid4(),client.identities["me"].user_id,program,cohort,group))
        env={"REQUEST_METHOD":"POST","HTTP_COOKIE":"__Host-qisha_session="+me.identifier,
             "HTTP_ORIGIN":contracts.ORIGIN,"HTTP_X_CSRF_TOKEN":me.csrf_token,"HTTP_SEC_FETCH_SITE":"same-origin"}
        def connect(role="qisha_app"):
            db=client.fixture.connect(role)
            db.autocommit=True
            return db
        selected_group={"id":None}
        def current_authority(db,scope,action):
            if not bind_postgres_import_request(db,env,client.session_policy):return None
            actor=postgres_current_session(db,me.identifier)
            if actor is None or actor.role.value!="MEOfficer" or not actor.covers((scope["program_id"],scope["cohort_id"],selected_group["id"])):
                return None
            now=db.execute("SELECT clock_timestamp()").fetchone()[0]
            facts=PostgresStaffAssignmentReader(db,me.identifier).assignments(
                tenant_id=tenant,user_id=actor.user_id,as_of=now)
            if not any((f.program_id,f.cohort_id,f.group_id,f.duty)==
                       (scope["program_id"],scope["cohort_id"],selected_group["id"],"me")
                       and f.revoked_at is None for f in facts):return None
            return tenant,actor.user_id
        def authority(db,scope,action):
            client.fixture.bind(db)
            return current_authority(db,scope,action)
        store=Store(connect,authority,append_import_event,
                    lambda db,scope,action,actor:current_authority(db,scope,action)==actor)
        def worker(job):
            lease=str(uuid4())
            with connect("postgres") as db:
                db.execute("SELECT f05_03_private.claim_job(%s,%s,sha256(convert_to(%s,'UTF8')))",(tenant,job,lease))
            with connect("qisha_worker") as db:
                return perform(db,lease,job,
                    lambda sql,t,u,b,state:sql.execute("SELECT app.import_worker_authorized(%s)",(b,)).fetchone()[0],
                    make_validate_rows(parse_number),ingest_committed,append_import_event)
        group_scores=((str(client.fixture.group),2,"13" if raw_only else "90"),
                      (str(client.fixture.other_group if later_run is None else client.fixture.group),6,"11" if raw_only else "60"))
        # evidence maps a group position to one (pre, post) pair per member; None is a missing result.
        for position,(group,count,score) in enumerate(group_scores):
            results=(evidence or {}).get(position,[("10" if raw_only else "70",score)]*count)
            repeated=later_run is not None and position==1
            if repeated:
                results=results[:len(members)]
            count=len(results)
            rows=sum(value is not None for pair in results for value in pair)
            if not repeated:
                scope=dict(tenant_id=tenant,program_id=program,cohort_id=cohort,group_id=group,roster_version_id=str(uuid4()))
            destination_scope=(tenant,program,cohort,group)
            bundle=handler.import_snapshot(headers,target,policy,date.today(),destination=destination_scope,definition_bundle=True,
                **({"instrument_id":instrument} if raw_only else {}))
            if raw_only:
                self.assertEqual(set(bundle["versions"]),{"instruments","attempt-policies"})
            self.assertEqual(bundle["definition_scope"],(tenant,program,cohort,None))
            if not repeated:
                members={"L2-PSEUDO-"+uuid4().hex:str(uuid4()) for _ in range(count)}
            roster={"scope":scope,"status":"frozen","memberships":[dict(trainee_in_program_id=member,trainee_pseudo_id=pseudo,eligible=True) for pseudo,member in members.items()]}
            destination=dict(scope=scope,versions=bundle["versions"],target=target,policy=policy,as_of=date.today().isoformat(),
                validation=dict(eligible=members,instrument=list(bundle["instrument"]),bounds=[0,100],items=[tool["items"][0]["item_version_id"]],assessors=[],occurrences=occurrences,separator="."))
            if raw_only:
                destination.pop("target")
                destination.update(instrument=instrument,measurement_mode="raw_units")
                destination["validation"].update(bounds=None,raw_unit="seconds",measurement_mode="raw_units")
            receipt=hashlib.sha256(json.dumps(destination,sort_keys=True,separators=(",",":")).encode()).hexdigest()
            batch=str(uuid4())
            # Persisted synthetic permitted source setup; this is not an upload-gate test.
            # Actual observations/status/audit are written only by the leased worker.
            with client.fixture.connect() as db:
                if not repeated:
                    db.execute("INSERT INTO core.roster_version(tenant_id,program_id,cohort_id,group_id,id) VALUES(%s,%s,%s,%s,%s)",tuple(scope.values()))
                    for pseudo,member in members.items():
                        db.execute("INSERT INTO core.trainee_in_program(tenant_id,program_id,id,pseudo_id) VALUES(%s,%s,%s,%s)",(tenant,program,member,pseudo))
                        db.execute("INSERT INTO core.roster_membership VALUES(%s,%s,%s,%s,%s,true)",(tenant,program,scope["roster_version_id"],uuid4(),member))
                    db.execute("UPDATE core.roster_version SET version=2,frozen_at=clock_timestamp(),frozen_by=%s WHERE tenant_id=%s AND id=%s",(client.identities["me"].user_id,tenant,scope["roster_version_id"]))
                db.execute("""INSERT INTO "import".import_batch(tenant_id,id,program_id,cohort_id,template_id,template_digest,creator,replay_key,request_digest,state,version,rows_read,trailing_blanks,destination,destination_digest)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'synthetic-source','staged',2,%s,0,%s,%s)""",
                    (tenant,batch,program,cohort,template,template_digest,client.identities["me"].user_id,str(uuid4()),rows,Jsonb(destination),receipt))
                locator=0
                for pseudo,pair in zip(members,results):
                    for occasion,value in zip(("pre","post"),pair):
                        if value is None:
                            continue
                        locator+=1
                        cells=dict(trainee_pseudo_id=pseudo,occasion=occasion,raw_score=value,attempt_seq="1",instrument_code=bundle["instrument"][0],instrument_version=bundle["instrument"][1],result_status="submitted",assessment_timestamp=observed[position])
                        db.execute('INSERT INTO "import".source_record(tenant_id,batch_id,row_locator,cells) VALUES(%s,%s,%s,%s)',(tenant,batch,locator,Jsonb(cells)))
            selected_group["id"]=group
            import_scope={key:scope[key] for key in ("program_id","cohort_id")}
            counts=worker(store.command(import_scope,batch,"validate",2,None,str(uuid4())))
            with client.fixture.connect() as db:
                version=db.execute('SELECT version FROM "import".import_batch WHERE tenant_id=%s AND id=%s',(tenant,batch)).fetchone()[0]
            worker(store.command(import_scope,batch,"commit",version,counts,str(uuid4()),reason_code="import_confirmation_recorded"))
            with client.fixture.connect() as db:
                run=create_committed_run(db,batch,scope=scope,roster=roster,definitions=bundle,
                    applicability=None if raw_only else {"scope":scope,"target":bundle["versions"]["targets"],"universal":True})
                save_run(db,scope,batch,run)
                restored=load_run(db,scope,run.id)
                self.assertTrue(reproduce(restored)["match"])
                if raw_only:
                    self.assertEqual(restored.versions["source_contract"],"raw-units/1")
                    self.assertEqual(restored.result["raw_unit"],"seconds")
            requests.append(dict(scope,run_id=run.id))
            components.append({k:v for k,v in scope.items() if k!="tenant_id"})

        @contextmanager
        def application(proof):
            with client.fixture.connect("qisha_app") as db,db.transaction():
                client.fixture.bind(db)
                yield db
        if after_sources:
            return after_sources(client,me,application,requests)
        with application(me.identifier) as db:
            rows=read_postgres_aggregate_inputs(db,me.identifier,requests)
            exact=_verified_evidence(requests,rows).result
        if raw_only:
            self.assertEqual((exact["E"],exact["K"],exact["V"],exact["A"]),(8,8,0,0))
            self.assertEqual(exact["improvement_raw"],Fraction(3,2))
            self.assertEqual(exact["raw_unit"],"seconds")
            for name in ("target","improvement_pp","attainment_pct","mean_gap_pp","evidence_coverage_pct"):
                self.assertIsNone(exact[name])
        else:
            self.assertEqual((exact["E"],exact["K"],exact["V"],exact["A"]),(8,8,8,2))
            self.assertEqual(exact["improvement_pp"],Fraction(-5,2))
        app=create_postgres_aggregate_app(open_application=application,session_policy=client.session_policy)
        version_set=dict(post_instrument_version_id=instrument,post_occurrence_id=occurrences["post"],attempt_policy_version_id=policy)
        if not raw_only:version_set.update(map_version_id=mapping,target_version_id=target)
        body={"component_scopes":components,"version_set":version_set}
        key=str(uuid4())
        def invoke(payload=body,command_key=key):
            data=json.dumps(payload).encode()
            response={}
            environ=dict(PATH_INFO="/api/v1/aggregate-runs",REQUEST_METHOD="POST",CONTENT_TYPE="application/json",CONTENT_LENGTH=str(len(data)),
                HTTP_COOKIE="__Host-qisha_session="+me.identifier,HTTP_ORIGIN=contracts.ORIGIN,HTTP_X_CSRF_TOKEN=me.csrf_token,HTTP_IDEMPOTENCY_KEY=command_key)
            environ["wsgi.input"]=io.BytesIO(data)
            def start(status,headers):response.update(status=int(status[:3]),headers=dict(headers))
            result=b"".join(app(environ,start))
            return response,json.loads(result)
        first,projection=invoke()
        self.assertEqual(first["status"],202,projection)
        self.assertEqual(projection,{"state":"withheld"})
        replay,_=invoke()
        self.assertEqual(replay["headers"].get("Idempotent-Replayed"),"true")
        if raw_only:
            injected={**body,"raw_unit":"minutes"}
            rejected,_=invoke(injected,str(uuid4()))
            self.assertEqual(rejected["status"],422)
            targeted={**body,"version_set":{**version_set,"target_version_id":str(uuid4())}}
            rejected,_=invoke(targeted,str(uuid4()))
            self.assertEqual(rejected["status"],422)
        with client.fixture.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM measure.aggregate_run WHERE tenant_id=%s",(tenant,)).fetchone()[0],1)
            db.execute("UPDATE core.staff_assignment SET revoked_at=clock_timestamp(),revocation_reason='synthetic_scope_revoked' WHERE tenant_id=%s AND user_id=%s AND duty='me'",(tenant,client.identities["me"].user_id))
        revoked,_=invoke()
        self.assertEqual(revoked["status"],404)
