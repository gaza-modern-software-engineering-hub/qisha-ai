"""JWT verification with a rotating JWKS file (RS256): rotation without restart, bounded refresh, secure failure, claims policy. Fictional identities and throwaway keys only."""
import json
import tempfile
import time
import unittest
from pathlib import Path

import svc_testkit as kit

if not kit.MISSING:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    import svc_auth
    import svc_config

ISS, AUD = "https://idp.example.invalid/", "qisha-ml"


def keypair():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def jwk(private, kid):
    d = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private.public_key()))
    d.update(kid=kid, use="sig", alg="RS256")
    return d


@unittest.skipIf(kit.MISSING, kit.MISSING or "")
class JwksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a, cls.b, cls.c = keypair(), keypair(), keypair()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.file = Path(self.dir.name) / "jwks.json"
        self.now = 1000.0
        self.reads = 0
        self.write({"keys": [jwk(self.a, "ka")]})

    def tearDown(self):
        self.dir.cleanup()

    def write(self, doc):
        self.file.write_text(json.dumps(doc) if not isinstance(doc, str) else doc, encoding="utf-8")

    def verifier(self, **extra):
        env = {"ML_ENV": "test", "ML_DATABASE_URL": "postgresql://unused/x", "ML_ARTIFACT_ROOT": self.dir.name, "ML_AUTH_ISSUER": ISS, "ML_AUTH_AUDIENCE": AUD,
               "ML_AUTH_MODE": "jwt", "ML_AUTH_JWKS_FILE": str(self.file), "ML_AUTH_JWKS_MIN_REFRESH_SECONDS": "30"}
        env.update(extra)
        v = svc_auth.Verifier(svc_config.load(env), clock=lambda: self.now)
        original = v._read

        def counting():
            self.reads += 1
            return original()
        v._read = counting
        return v

    def token(self, private, kid, tenant="T-A", roles=("institution_requester",), lifetime=600, **claims):
        now = int(time.time())
        body = {"iss": ISS, "aud": AUD, "sub": "u1", "tenant_id": tenant, "roles": list(roles), "iat": now, "exp": now + lifetime}
        body.update(claims)
        return "Bearer " + jwt.encode({k: v for k, v in body.items() if v is not None}, private, algorithm="RS256", headers={"kid": kid})

    def refused(self, v, header, code):
        with self.assertRaises(svc_auth.Unauthenticated) as cm:
            v.verify(header)
        self.assertEqual(str(cm.exception), code)

    def test_valid_token_is_accepted_and_identity_comes_only_from_the_token(self):
        ident = self.verifier().verify(self.token(self.a, "ka", tenant="T-A"))
        self.assertEqual((ident.tenant, ident.subject), ("T-A", "u1"))

    def test_rotation_without_restart_and_refresh_is_bounded(self):
        v = self.verifier()
        new = self.token(self.b, "kb")
        self.refused(v, new, "unknown_signing_key")  # first unknown key id: one re-read, file has no kb yet
        self.write({"keys": [jwk(self.a, "ka"), jwk(self.b, "kb")]})
        reads = self.reads
        self.refused(v, new, "unknown_signing_key")  # inside the interval: no re-read, still refused
        self.assertEqual(self.reads, reads)
        self.now += 31
        self.assertEqual(v.verify(new).tenant, "T-A")  # after the interval the rotated key is picked up
        self.assertEqual(v.verify(self.token(self.a, "ka")).tenant, "T-A")  # the old key still works while published

    def test_flood_of_unknown_key_ids_causes_one_reread_per_interval(self):
        v = self.verifier()
        for i in range(50):
            self.refused(v, self.token(self.c, "kx%d" % i), "unknown_signing_key")
        self.assertEqual(self.reads, 1)

    def test_broken_file_on_refresh_keeps_the_keys_already_loaded(self):
        v = self.verifier()
        for broken in ("{not json", json.dumps({"keys": []}), json.dumps({"keys": [{"kid": "z"}]})):
            self.write(broken)
            self.now += 31
            self.refused(v, self.token(self.c, "kz"), "unknown_signing_key")
            self.assertEqual(v.verify(self.token(self.a, "ka")).tenant, "T-A")
        self.file.unlink()
        self.now += 31
        self.refused(v, self.token(self.c, "kz"), "unknown_signing_key")
        self.assertEqual(v.verify(self.token(self.a, "ka")).tenant, "T-A")

    def test_startup_refuses_a_broken_key_file(self):
        self.write("{not json")
        with self.assertRaises(Exception):
            self.verifier()

    def test_a_removed_key_is_not_removed_until_a_refresh_succeeds_then_it_is(self):
        v = self.verifier()
        self.write({"keys": [jwk(self.b, "kb")]})
        self.refused(v, self.token(self.c, "kq"), "unknown_signing_key")  # triggers the re-read; ka is gone now
        self.refused(v, self.token(self.a, "ka"), "unknown_signing_key")

    def test_a_revoked_key_stops_being_trusted_after_the_max_age_without_any_unknown_key_traffic(self):
        v = self.verifier(ML_AUTH_JWKS_MAX_AGE_SECONDS="300")
        self.write({"keys": [jwk(self.b, "kb")]})  # the operator removes key a
        self.assertEqual(v.verify(self.token(self.a, "ka")).tenant, "T-A")  # inside the max age the loaded keys are still used
        self.now += 301
        self.refused(v, self.token(self.a, "ka"), "unknown_signing_key")
        self.assertEqual(v.verify(self.token(self.b, "kb")).tenant, "T-A")

    def test_a_failed_periodic_refresh_keeps_the_keys_and_does_not_retry_on_every_request(self):
        v = self.verifier(ML_AUTH_JWKS_MAX_AGE_SECONDS="300")
        self.file.unlink()
        self.now += 301
        reads = self.reads
        for _ in range(5):
            self.assertEqual(v.verify(self.token(self.a, "ka")).tenant, "T-A")
        self.assertEqual(self.reads, reads + 1)

    def test_token_signed_by_a_different_key_with_a_known_kid_is_invalid(self):
        self.refused(self.verifier(), self.token(self.b, "ka"), "token_invalid")

    def test_expired_wrong_audience_wrong_issuer_and_missing_claims(self):
        v = self.verifier()
        self.refused(v, self.token(self.a, "ka", iat=int(time.time()) - 5000, exp=int(time.time()) - 4000), "token_expired")
        self.refused(v, self.token(self.a, "ka", aud="other"), "token_invalid")
        self.refused(v, self.token(self.a, "ka", iss="https://evil.example.invalid/"), "token_invalid")
        self.refused(v, self.token(self.a, "ka", exp=None), "token_invalid")
        self.refused(v, self.token(self.a, "ka", tenant=None), "token_identity_invalid")
        self.refused(v, self.token(self.a, "ka", tenant="../T-B"), "token_identity_invalid")

    def test_no_known_role_is_denied_and_unknown_roles_are_dropped(self):
        v = self.verifier()
        with self.assertRaises(Exception):
            v.verify(self.token(self.a, "ka", roles=("god_mode",)))
        self.assertEqual(v.verify(self.token(self.a, "ka", roles=("institution_requester", "god_mode"))).roles, ("institution_requester",))

    def test_algorithm_confusion_and_none_are_refused(self):
        v = self.verifier()
        pub = jwt.algorithms.RSAAlgorithm.to_jwk(self.a.public_key())
        hs = jwt.encode({"iss": ISS, "aud": AUD, "sub": "u", "tenant_id": "T-A", "roles": ["institution_requester"], "iat": int(time.time()), "exp": int(time.time()) + 60}, "x" * 40,
                        algorithm="HS256", headers={"kid": "ka"})
        self.refused(v, "Bearer " + hs, "token_invalid")
        self.assertTrue(pub)
        none = jwt.encode({"iss": ISS}, None, algorithm="none", headers={"kid": "ka"})
        self.refused(v, "Bearer " + none, "token_invalid")

    def test_token_lifetime_policy(self):
        v = self.verifier(ML_AUTH_MAX_TOKEN_SECONDS="3600")
        self.assertEqual(v.verify(self.token(self.a, "ka", lifetime=3600)).tenant, "T-A")
        self.refused(v, self.token(self.a, "ka", lifetime=3601), "token_lifetime_too_long")

    def test_oversized_and_malformed_authorization_headers(self):
        v = self.verifier()
        self.refused(v, "Bearer " + "a" * 9000, "token_too_large")
        self.refused(v, None, "bearer_token_required")
        self.refused(v, "Basic abc", "bearer_token_required")
        self.refused(v, "Bearer not.a.jwt", "token_invalid")


if __name__ == "__main__":
    unittest.main()
