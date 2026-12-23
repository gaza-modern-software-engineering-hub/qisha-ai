"""Content-addressed artifact storage. Artifacts are canonical JSON (never pickle), written once, verified on every load, one directory per tenant.
`ArtifactStore` is the interface an object store would implement later: save(tenant, obj) -> sha256, load(tenant, sha256) -> obj, remove(tenant, sha256), writable()."""
import json
import os
import uuid

import svc_paths  # noqa: F401
import q21_base as bs
from svc_store import ArtifactError


class LocalArtifactStore:
    def __init__(self, root):
        try:
            self.files = bs.FileStore(root)
        except OSError as err:
            raise ArtifactError("artifact_root_unusable") from err

    def _path(self, tenant, digest):
        return self.files.path(tenant, digest + ".json")

    def save(self, tenant, obj):
        digest = bs.sha(obj)
        try:
            path = self._path(tenant, digest)
            if os.path.exists(path):
                os.utime(path)  # re-use counts as fresh, so reconciliation cannot treat a file a publication is about to reference as stale
            else:
                os.makedirs(os.path.dirname(path), exist_ok=True)
                tmp = path + ".tmp-" + uuid.uuid4().hex
                with open(tmp, "x", encoding="utf-8", newline="\n") as f:
                    f.write(bs.canon(obj))
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
        except OSError as err:
            raise ArtifactError("artifact_write_failed") from err
        return digest

    def load(self, tenant, digest):
        try:
            with open(self._path(tenant, digest), encoding="utf-8") as f:
                obj = json.load(f)
            ok = bs.sha(obj) == digest
        except OSError:
            raise bs.Refused("artifact_missing") from None
        except ValueError:
            ok = False
        if not ok:
            raise bs.Refused("artifact_fingerprint_mismatch")
        return obj

    def remove(self, tenant, digest):
        """Cleanup after revocation is an explicit operator action; the database keeps the fingerprint."""
        path = self._path(tenant, digest)
        if os.path.exists(path):
            os.remove(path)

    def writable(self):
        probe = os.path.join(self.files.root, ".probe-" + uuid.uuid4().hex)
        try:
            with open(probe, "x", encoding="ascii") as f:
                f.write("ok")
            os.remove(probe)
            return True
        except OSError:
            return False
