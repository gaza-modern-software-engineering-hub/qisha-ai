"""v1.20: tenant-scoped canonical store (in memory; the persistence layer belongs to the Full-Stack track). Standard library only.

- Idempotent ingestion: the same record twice is accepted once (DUPLICATE_IGNORED).
- A different record under the same natural key is a CONFLICT: the first one stays, the new one is quarantined with a reason and never reaches a feature.
- Invalid records are quarantined, not stored. Late-arriving records are stored with their own availability time; features only see records available at their cut-off.
- Outcomes are versioned: a later version supersedes an earlier one for readers whose cut-off is at or after its availability time.
- Feature snapshots are immutable: the same id with different content is refused.
- Tenant isolation: every read goes through a TenantView bound to one tenant; a record whose tenant differs from the view is refused; there is no API that reads across tenants."""
import copy
from canon_schema import NATURAL_KEY, content_sha, ingest_key, validate


class TenantViolation(PermissionError):
    pass


class ImmutableSnapshot(ValueError):
    pass


class CanonicalStore:
    def __init__(self):
        self._records = {}      # (tenant, entity) -> {ingest_key: record}
        self._digest = {}       # ingest_key -> content sha
        self.quarantine = []    # {"tenant_id", "entity", "reason", "errors", "ingest_key"}  (never contains record values)

    def _quarantine(self, entity, record, reason, errors=()):
        tenant = record.get("tenant_id") if isinstance(record, dict) else None
        self.quarantine.append({"tenant_id": tenant, "entity": entity, "reason": reason, "errors": list(errors)})

    def ingest(self, entity, record, as_tenant):
        """as_tenant is the caller's tenant. Returns INGESTED, DUPLICATE_IGNORED, CONFLICT_QUARANTINED or INVALID_QUARANTINED."""
        if not isinstance(record, dict) or record.get("tenant_id") != as_tenant:
            raise TenantViolation("record_tenant_differs_from_caller")
        errors = validate(entity, record)
        if errors:
            self._quarantine(entity, record, "INVALID", errors)
            return "INVALID_QUARANTINED"
        key, sha = ingest_key(entity, record), content_sha(record)
        bucket = self._records.setdefault((as_tenant, entity), {})
        if key in bucket:
            if self._digest[key] == sha:
                return "DUPLICATE_IGNORED"
            if entity == "feature_snapshot":
                raise ImmutableSnapshot("snapshot_content_changed:%s" % record["snapshot_id"])
            self._quarantine(entity, record, "CONFLICT", ["same_natural_key_different_content"])
            return "CONFLICT_QUARANTINED"
        bucket[key] = copy.deepcopy(record)
        self._digest[key] = sha
        return "INGESTED"

    def view(self, tenant_id):
        return TenantView(self, tenant_id)

    def _all(self, tenant, entity):
        return list(self._records.get((tenant, entity), {}).values())


class TenantView:
    """The only read path. Bound to one tenant for its whole life."""

    def __init__(self, store, tenant_id):
        self._store, self.tenant_id = store, tenant_id

    def records(self, entity, available_at=None, **where):
        out = []
        for r in self._store._all(self.tenant_id, entity):
            if r["tenant_id"] != self.tenant_id:
                raise TenantViolation("foreign_record_in_view")
            if available_at is not None and "availability_time" in r and r["availability_time"] > available_at:
                continue
            if all(r.get(k) == v for k, v in where.items()):
                out.append(r)
        return sorted(out, key=lambda r: [str(r.get(k)) for k in NATURAL_KEY[entity]])

    def count(self, entity):
        return len(self._store._all(self.tenant_id, entity))

    def entities_present(self):
        return sorted(e for (t, e), b in self._store._records.items() if t == self.tenant_id and b)

    def outcome_as_of(self, learner_id, course_id, outcome_type, as_of):
        """The latest outcome version the institution already knew at `as_of`, or None. Later versions supersede earlier ones; unavailable ones are invisible."""
        known = self.records("outcome_event", available_at=as_of, learner_id=learner_id, course_id=course_id, outcome_type=outcome_type)
        return max(known, key=lambda r: r["outcome_version"]) if known else None

    def read_other_tenant(self, other_tenant, entity):  # the refusal is the feature
        raise TenantViolation("cross_tenant_read_refused:%s" % other_tenant)
