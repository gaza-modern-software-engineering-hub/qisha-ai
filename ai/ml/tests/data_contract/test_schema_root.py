"""v1.3 minor remediation: the research JSON Schema enforces its root and selected definitions (no unenforced root)."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline_helpers as h  # noqa: E402

sv = sys.modules["schema_validator"]
SCHEMA = json.loads((h.ROOT / "contracts" / "research-input.schema.json").read_text(encoding="utf-8"))
SHA = "a" * 64
GOOD = {
    "SourceRelease": {"source_id": "S", "namespace": "N", "version": "v", "sha256": SHA, "files": [{"path": "data/a.json", "sha256": SHA, "size": 1}],
                      "data_kind": "SYNTHETIC", "rights_version": "R"},
    "RightsReceipt": {"source_id": "S", "version": "v", "purpose": "p", "action": "research_use", "rights_version": "R", "authorizing_party": "A", "decision": "HOLD"},
    "EnrollmentEvent": {"enrollment_key": "e", "event_type": "registration", "event_time": 0, "available_time": 0, "source_grain_key": "g"},
    "MeasurementRecord": {"participant_key": "p", "outcome": "o", "occasion": "x", "representation": "wide", "value": None, "unit": "u", "instrument": "i"},
    "Dataset": {"family": "enrollment", "records": [{"enrollment_key": "e", "event_type": "registration", "event_time": 0, "available_time": 0,
                                                       "source_grain_key": "g"}]},
}


class RootEnforced(unittest.TestCase):
    def test_root_declares_object_and_oneOf_of_all_record_definitions(self):
        self.assertEqual(SCHEMA["type"], "object")
        refs = {x["$ref"].rsplit("/", 1)[1] for x in SCHEMA["oneOf"]}
        self.assertEqual(refs, set(GOOD))
        self.assertIn("$comment", SCHEMA)
        self.assertNotIn("notes", SCHEMA)

    def test_every_definition_is_reachable_from_root(self):
        reach, stack = set(), list(SCHEMA["oneOf"])
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                for k, v in node.items():
                    if k == "$ref":
                        name = v.rsplit("/", 1)[1]
                        if name not in reach:
                            reach.add(name)
                            stack.append(SCHEMA["definitions"][name])
                    else:
                        stack.append(v)
            elif isinstance(node, list):
                stack.extend(node)
        self.assertEqual(reach, set(SCHEMA["definitions"]), "unreachable (unenforced) definitions")

    def test_each_valid_document_passes_root_and_exactly_one_definition(self):
        for name, doc in GOOD.items():
            with self.subTest(name):
                self.assertEqual(sv.validate(doc, SCHEMA), [])
                ok = [n for n in GOOD if not sv.validate(doc, {"$ref": "#/definitions/" + n}, SCHEMA)]
                self.assertEqual(ok, [name])

    def test_invalid_roots_are_refused(self):
        bad = [None, 5, "x", [], True, {}, {"family": "enrollment"}, dict(GOOD["EnrollmentEvent"], extra=1),
               dict(GOOD["EnrollmentEvent"], event_time=True), dict(GOOD["EnrollmentEvent"], event_type="login"),
               {**GOOD["EnrollmentEvent"], **{"unit": "u"}}, dict(GOOD["SourceRelease"], data_kind="REAL"),
               dict(GOOD["MeasurementRecord"], value=5), dict(GOOD["RightsReceipt"], decision="APPROVED")]
        for doc in bad:
            with self.subTest(doc=repr(doc)[:60]):
                self.assertNotEqual(sv.validate(doc, SCHEMA), [])

    def test_v14_nested_dataset_records_are_validated_by_the_schema_itself(self):
        good = GOOD["Dataset"]
        self.assertEqual(sv.validate(good, SCHEMA), [])
        bad_records = [{}, {"enrollment_key": "e"}, dict(good["records"][0], event_time=True), dict(good["records"][0], extra=1),
                       dict(good["records"][0], event_type="login"), GOOD["MeasurementRecord"]]
        for rec in bad_records:
            with self.subTest(rec=repr(rec)[:50]):
                self.assertNotEqual(sv.validate(dict(good, records=[good["records"][0], rec]), SCHEMA), [])
        meas = {"family": "measurement", "records": [GOOD["MeasurementRecord"]]}
        self.assertEqual(sv.validate(meas, SCHEMA), [])
        self.assertNotEqual(sv.validate({"family": "measurement", "records": [good["records"][0]]}, SCHEMA), [])  # family/record mismatch
        self.assertNotEqual(sv.validate({"family": "other", "records": [good["records"][0]]}, SCHEMA), [])
        self.assertNotEqual(sv.validate({"family": "enrollment", "records": []}, SCHEMA), [])

    def test_selected_definition_is_enforced_not_just_root(self):
        self.assertNotEqual(sv.validate(GOOD["MeasurementRecord"], {"$ref": "#/definitions/EnrollmentEvent"}, SCHEMA), [])
        self.assertNotEqual(sv.validate(GOOD["EnrollmentEvent"], {"$ref": "#/definitions/MeasurementRecord"}, SCHEMA), [])

    def test_unsupported_or_unknown_refs_raise_not_pass(self):
        for ref in ("#/definitions/Nope", "http://x/y", "#/properties/a"):
            with self.subTest(ref=ref):
                with self.assertRaises(ValueError):
                    sv.validate({}, {"$ref": ref}, SCHEMA)

    def test_pattern_is_full_match_and_errors_carry_no_values(self):
        self.assertNotEqual(sv.validate("abc\n", {"type": "string", "pattern": r"^\S(.*\S)?$"}), [])
        errs = sv.validate({"enrollment_key": "SECRET-X", "bogus-SECRET": 1}, {"$ref": "#/definitions/EnrollmentEvent"}, SCHEMA)
        self.assertNotIn("SECRET", json.dumps(errs))

    def test_bool_is_not_integer_or_number(self):
        for t in ("integer", "number"):
            self.assertNotEqual(sv.validate(True, {"type": t}), [])
        self.assertEqual(sv.validate(5, {"type": ["integer", "null"]}), [])
        self.assertNotEqual(sv.validate(5.0, {"type": "integer"}), [])


if __name__ == "__main__":
    unittest.main()
