import unittest
from datetime import date
from types import SimpleNamespace
from qisha.modules.m04.measurement import approved_applicability
from qisha.modules.m04.skill_definition import canonical, fingerprint, Rejected
ID='11111111-1111-4111-8111-111111111111'
OTHER='22222222-2222-4222-8222-222222222222'
class ProvenanceTests(unittest.TestCase):
 def target(self, rule=None):
  c=dict(map_version_id=ID,skill_version_id=ID,instrument_version_id=ID,value=80,valid_from='2026-01-01',valid_until='2027-01-01')
  if rule is not None: c['applicability']=rule
  text=canonical(c).decode()
  return SimpleNamespace(kind='targets',tenant_id=ID,scope=(ID,None,None),status='approved',approved_by=OTHER,drafted_by=ID,content=text,content_sha256=fingerprint(text),id=OTHER,def_version='v1',version=3)
 def resolve(self,t,tenant=ID):
  return approved_applicability(t,tenant_id=tenant,scope=(ID,None,None),participant_id=ID,as_of=date(2026,6,1))
 def test_override_and_provenance(self):
  r=self.resolve(self.target({'universal':True,'assertions':{ID:'invalid'}}))
  self.assertFalse(r['applicable']); self.assertEqual(r['version'],3)
 def test_legacy_and_universal(self):
  self.assertFalse(self.resolve(self.target())['applicable'])
  self.assertTrue(self.resolve(self.target({'universal':True,'assertions':{}}))['applicable'])
 def test_scope_status_digest_and_sod(self):
  for field,value in [('status','draft'),('approved_by',ID),('content_sha256','0'*64)]:
   t=self.target(); setattr(t,field,value)
   with self.assertRaises(Rejected): self.resolve(t)
  with self.assertRaises(Rejected): self.resolve(self.target(),OTHER)
 def test_malformed(self):
  for rule in [{'universal':1,'assertions':{}},{'universal':True,'assertions':{'name':'valid'}},{'universal':True,'assertions':{ID:'approved'}}]:
   with self.assertRaises(Rejected): self.resolve(self.target(rule))
