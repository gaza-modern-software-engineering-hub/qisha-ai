"""Raw source contract boundaries; actual persisted approval is covered in PG."""
import copy
import hashlib
import json
import unittest
from types import SimpleNamespace
from datetime import date
from uuid import UUID

from test_s1_bl_027_provenance import snapshot
import test_s1_bl_027_canonical_aggregation as canonical_support
from qisha.modules.m05.composition import destination_snapshot
from qisha.modules.m05.validation import validate_observation
from qisha.modules.m06.aggregation_postgres import _verified_evidence
from qisha.modules.m06.provenance import CalculationRun, _decode, reproduce
from qisha.modules.m15.numbers import parse_number


def raw_manifest():
    value=snapshot()
    value.update(bounds=None,target=None,raw_unit="seconds",universal_applicability=False,applicability=None)
    value["versions"]["definitions"]={key:ref for key,ref in value["versions"]["definitions"].items()
                                     if key in {"instruments","attempt-policies"}}
    value["versions"]["source_contract"]="raw-units/1"
    return value


class RawSourceContractTests(unittest.TestCase):
    def test_tagged_target_free_manifest_reproduces(self):
        run=CalculationRun.create(snapshot=raw_manifest())
        self.assertTrue(reproduce(run)["match"])
        self.assertEqual(set(run.versions["definitions"]),{"instruments","attempt-policies"})
        self.assertIsNone(run.result["improvement_pp"])
        self.assertEqual(run.result["raw_unit"],"seconds")

    def test_raw_contract_cannot_supply_target_bounds_or_backdate_engine(self):
        for patch in ({"target":"80"},{"bounds":("0","100")},{"raw_unit":None},
                      {"universal_applicability":True},{"engine_version":"S1-BL-026/1"}):
            value=raw_manifest();value.update(patch)
            with self.subTest(patch=patch),self.assertRaises(ValueError):CalculationRun.create(snapshot=value)
        value=raw_manifest();value["versions"]["definitions"]["targets"]=snapshot()["versions"]["definitions"]["targets"]
        with self.assertRaises(ValueError):CalculationRun.create(snapshot=value)

    def test_worker_requires_unit_and_preserves_normalized_range_check(self):
        row=dict(trainee_pseudo_id="p",instrument_code="test",instrument_version="v1",occasion="post",
                 attempt_seq="1",assessment_timestamp="2030-01-01T00:00:00Z",result_status="submitted",raw_score="150")
        bindings=dict(eligible={"p":"subject"},instrument=("test","v1"),occurrences={"post":"after"},
                      items=set(),assessors=set(),parse=parse_number,separator=".")
        self.assertEqual(validate_observation(row,bounds=None,raw_unit="seconds",**bindings).status,"accepted")
        self.assertEqual(validate_observation(row,bounds=None,**bindings).status,"rejected")
        self.assertEqual(validate_observation(row,bounds=(0,100),**bindings).reason,"EX-INVALID-RANGE")

    def test_destination_derives_raw_mode_without_dummy_target(self):
        data=raw_manifest();scope=data["scope"];instrument=data["versions"]["instrument"]["id"]
        refs=data["versions"]["definitions"]
        def definitions(headers,target,policy,as_of,**options):
            self.assertIsNone(target)
            self.assertEqual(options["instrument_id"],instrument)
            return refs,dict(instrument=["test","v1"],items=[],bounds=None,raw_unit="seconds",measurement_mode="raw_units")
        roster=dict(status="frozen",scope=scope,memberships=[dict(trainee_pseudo_id="p",trainee_in_program_id=str(UUID(int=1000)),eligible=True)])
        destination=destination_snapshot(SimpleNamespace(tenant_id=scope["tenant_id"]),scope,definitions,
            lambda *args,**kwargs:roster,{},None,refs["attempt-policies"]["id"],date(2030,1,1),
            instrument_id=instrument,resolve_assessment_context=lambda *args:dict(occurrences={"post":"after"},assessors=[],separator="."))
        self.assertNotIn("target",destination)
        self.assertEqual(destination["instrument"],instrument)
        self.assertEqual(destination["validation"]["raw_unit"],"seconds")

    def raw_fixture(self,group,unit):
        request,row=canonical_support.CanonicalAggregationTests().fixture(group=group)
        data=_decode(json.loads(row[1]));destination=copy.deepcopy(row[5])
        refs={key:copy.deepcopy(ref) for key,ref in data["versions"]["definitions"].items()
              if key in {"instruments","attempt-policies"}}
        number=120 if unit=="seconds" else 121
        refs["instruments"]["id"]=str(UUID(int=number))
        refs["attempt-policies"]["id"]=str(UUID(int=number+20))
        content={"instruments":dict(measurement_type="knowledge",raw_unit=unit),
                 "attempt-policies":dict(instrument_version_id=refs["instruments"]["id"],selection_rule="first_valid")}
        payloads={}
        for kind,value in content.items():
            text=json.dumps(value,sort_keys=True,separators=(",",":"))
            refs[kind]["sha256"]=hashlib.sha256(text.encode()).hexdigest()
            payloads[kind]=dict(refs[kind],content=text,kind=kind,drafted_by="drafter",approved_by="reviewer",
                                approval_time=row[9][kind]["approval_time"])
        destination.pop("target");destination.update(versions=refs,instrument=refs["instruments"]["id"],
            policy=refs["attempt-policies"]["id"],measurement_mode="raw_units")
        destination["validation"].update(bounds=None,raw_unit=unit,measurement_mode="raw_units")
        digest=hashlib.sha256(json.dumps(destination,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        data.update(bounds=None,target=None,raw_unit=unit,applicability=None,universal_applicability=False)
        data["versions"].update(definitions=refs,instrument=refs["instruments"],source_contract="raw-units/1")
        data["source"]["destination_sha256"]=digest
        data["compatibility"]=(request["tenant_id"],request["program_id"],tuple(sorted((kind,ref["id"],ref["sha256"]) for kind,ref in refs.items())))
        run=CalculationRun.create(snapshot=data);payload=run.storage_payload();request["run_id"]=run.id
        return request,(run.id,payload["snapshot_payload"],payload["result_payload"],payload["manifest_sha256"],row[4],
                        destination,row[6],digest,row[8],payloads)

    def test_mixed_unit_and_normalized_groups_cannot_aggregate(self):
        left,leftrow=self.raw_fixture(4,"seconds")
        right,rightrow=self.raw_fixture(5,"seconds")
        self.assertEqual(_verified_evidence([left,right],[leftrow,rightrow]).result["raw_unit"],"seconds")
        other,otherrow=self.raw_fixture(5,"minutes")
        with self.assertRaises(ValueError):_verified_evidence([left,other],[leftrow,otherrow])
        normal,normalrow=canonical_support.CanonicalAggregationTests().fixture(group=5)
        with self.assertRaises(ValueError):_verified_evidence([left,normal],[leftrow,normalrow])
