"""Exact internal aggregation and fixed public disclosure contracts."""
import copy
import hashlib
import json
import unittest
from fractions import Fraction
from datetime import datetime,timezone
from uuid import UUID

from test_s1_bl_027_provenance import snapshot
from qisha.modules.m06.aggregation_postgres import _verified_evidence, _requests
from qisha.modules.m06.provenance import CalculationRun
from qisha.modules.m06.snapshot import _committed_observations


class CanonicalAggregationTests(unittest.TestCase):
    def fixture(self, group=4, score="90", count=2):
        snap = snapshot(score)
        scope = snap["scope"]
        scope["group_id"] = str(UUID(int=group))
        scope["roster_version_id"] = str(UUID(int=group+100))
        members = [str(UUID(int=group*100+i)) for i in range(count)]
        snap["eligible"] = members
        snap["observations"] = []
        source_rows = []
        for i, member in enumerate(members):
            for occasion, value in (("pre", "70"), ("post", score)):
                key = str(UUID(int=10000+group*100+i*2+(occasion=="post")))
                locator = len(source_rows)+1
                snap["observations"].append(dict(member=member, occasion=occasion,
                    score=value, status="accepted", source_record_id=key,row_locator=locator))
                source_rows.append(dict(id=key,row_locator=locator,cells=dict(
                    trainee_pseudo_id=member,occasion=occasion,raw_score=value,result_status="submitted",
                    instrument_code="test",instrument_version="v1",assessment_timestamp="2030-01-01T12:00:00Z",attempt_seq="1")))
        definitions=snap["versions"]["definitions"]
        content={kind:{} for kind in definitions}
        content["instruments"]={"measurement_type":"knowledge","scale_l":0,"scale_u":100}
        content["targets"]={"value":80,"applicability":{"universal":True,"assertions":{}},
            "skill_version_id":definitions["skills"]["id"],"map_version_id":definitions["skill-maps"]["id"],
            "instrument_version_id":definitions["instruments"]["id"],"valid_from":"2020-01-01","valid_until":"2040-01-01"}
        content["skill-maps"]={key:content["targets"][key] for key in ("skill_version_id","instrument_version_id")}
        content["attempt-policies"]={"instrument_version_id":definitions["instruments"]["id"],"selection_rule":"first_valid"}
        payloads={}
        approved_at=datetime(2019,1,1,tzinfo=timezone.utc)
        snap["policy_approved_at"]=approved_at
        for kind,ref in definitions.items():
            text=json.dumps(content[kind],sort_keys=True,separators=(",",":"))
            ref["sha256"]=hashlib.sha256(text.encode()).hexdigest()
            payloads[kind]=dict(ref,content=text,kind=kind,drafted_by="drafter",approved_by="reviewer",approval_time=approved_at.isoformat())

        snap["versions"]["roster"]=scope["roster_version_id"]
        snap["compatibility"]=(scope["tenant_id"],scope["program_id"],tuple(sorted(
            (kind,ref["id"],ref["sha256"]) for kind,ref in definitions.items())))
        validation=dict(eligible={m:m for m in members}, instrument=["test","v1"],
                        occurrences={"pre":"before","post":"after"},separator=".",bounds=[0,100])
        destination=dict(scope=scope,versions=definitions,validation=validation,as_of="2030-01-01",
            target=definitions["targets"]["id"],policy=definitions["attempt-policies"]["id"])
        snap["observations"]=_committed_observations([(r["cells"],r["id"],r["row_locator"]) for r in source_rows],
            validation=validation,instrument=("test","v1"),eligible=validation["eligible"])
        digest=hashlib.sha256(json.dumps(destination,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        snap["source"]["destination_sha256"]=digest
        run=CalculationRun.create(snapshot=snap)
        stored=run.storage_payload()
        row=(run.id,stored["snapshot_payload"],stored["result_payload"],stored["manifest_sha256"],
             members,destination,run.source["batch"],digest,source_rows,payloads)
        return dict(scope,run_id=run.id),row

    def test_exact_count_weighted_and_detached(self):
        a,ar=self.fixture(score="90",count=2)
        b,br=self.fixture(group=5,score="60",count=6)
        evidence=_verified_evidence([a,b],[ar,br])
        self.assertEqual(evidence.result["E"],8)
        self.assertEqual(evidence.result["improvement_pp"],Fraction(-5,2))
        evidence.result["members"]=()
        self.assertEqual(len(evidence.result["members"]),8)

    def test_source_receipt_and_membership_cannot_be_attested(self):
        a,row=self.fixture()
        for index,value in ((4,[]),(7,"a"*64),(8,[])):
            bad=list(row);bad[index]=value
            with self.assertRaises(PermissionError):_verified_evidence([a],[tuple(bad)])
        bad=list(row);bad[8]=copy.deepcopy(row[8]);bad[8][0]["cells"]["raw_score"]="0"
        with self.assertRaises(PermissionError):_verified_evidence([a],[tuple(bad)])

    def test_duplicates_and_scope_refused(self):
        a,row=self.fixture()
        with self.assertRaises(PermissionError):_verified_evidence([a,a],[row,row])
        with self.assertRaises(PermissionError):_requests([dict(a,run_id="not-a-uuid")])

    def test_complete_source_attempt_order_and_instrument_grain_are_bound(self):
        request,row=self.fixture()
        for field,value in (("assessment_timestamp","2030-01-02T12:00:00Z"),("attempt_seq","2"),
                            ("instrument_version","other"),("item_code","unexpected")):
            modified=list(row)
            modified[8]=copy.deepcopy(row[8])
            modified[8][0]["cells"][field]=value
            with self.assertRaises(PermissionError):
                _verified_evidence([request],[tuple(modified)])
        modified=list(row);modified[8]=copy.deepcopy(row[8])
        extra=copy.deepcopy(modified[8][0]);extra["id"]="earlier-source";extra["row_locator"]=999
        extra["cells"]["assessment_timestamp"]="2029-12-01T12:00:00Z"
        modified[8].append(extra)
        with self.assertRaises(PermissionError):_verified_evidence([request],[tuple(modified)])
