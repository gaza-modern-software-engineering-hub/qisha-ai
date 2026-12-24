"""Skill content, scope references, validation, and immutable version model."""

from dataclasses import dataclass
from hashlib import sha256
from json import dumps, loads
from re import fullmatch
from unicodedata import category
from uuid import UUID


_CONTENT_FIELDS = ("title_ar", "title_en", "outcome_ar", "outcome_en")
_SCOPE_FIELDS = ("program_id", "cohort_id", "group_id")
_CREATE_REQUIRED = frozenset({"code", "def_version", "content"})
_CREATE_ALLOWED = _CREATE_REQUIRED | {"namespace", "scope"}
_PATCH_ALLOWED = frozenset({"content"})
_REASON_ALLOWED = frozenset({"code", "note"})


class Rejected(Exception):
    def __init__(self, code, errors=()):
        super().__init__(code)
        self.code = code
        self.errors = errors


def identifier(value):
    """Return canonical non-zero lowercase UUID string, or None."""
    try:
        parsed = UUID(value) if type(value) is str else None
        return value if parsed is not None and str(parsed) == value and parsed.int else None
    except ValueError:
        return None


def canonical(value):
    return dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _clean_text(value, *, limit):
    return (
        type(value) is str
        and 0 < len(value) <= limit
        and bool(value.strip())
        and not any(category(char).startswith("C") for char in value)
    )


def content_text(content):
    if type(content) is not dict or content.keys() != set(_CONTENT_FIELDS):
        raise Rejected("validation_failed", [{"pointer": "/content", "code": "invalid_schema"}])
    errors = []
    for key in sorted(_CONTENT_FIELDS):
        value = content[key]
        limit = 200 if key.startswith("title_") else 2000
        if not _clean_text(value, limit=limit):
            errors.append({"pointer": f"/content/{key}", "code": "invalid_value"})
    if errors:
        raise Rejected("validation_failed", errors)
    return canonical(content).decode("utf-8")


def scope_tuple(value):
    if (
        type(value) is not dict
        or "program_id" not in value
        or value.keys() - set(_SCOPE_FIELDS)
        or not all(identifier(item) for item in value.values())
        or ("group_id" in value and "cohort_id" not in value)
    ):
        raise Rejected("validation_failed", [{"pointer": "/scope", "code": "invalid_scope"}])
    return tuple(value.get(field) for field in _SCOPE_FIELDS)


def scope_json(scope):
    return {field: value for field, value in zip(_SCOPE_FIELDS, scope) if value is not None}


def token(value, limit):
    return (
        type(value) is str
        and len(value) <= limit
        and fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value) is not None
    )


def validate_create_payload(body, serialize=content_text):
    if type(body) is not dict:
        raise Rejected("validation_failed", [{"pointer": "", "code": "invalid_type"}])
    unknown = body.keys() - _CREATE_ALLOWED
    if unknown:
        raise Rejected(
            "field_not_permitted",
            [{"pointer": f"/{field}", "code": "not_permitted"} for field in sorted(unknown)],
        )
    missing = _CREATE_REQUIRED - body.keys()
    if missing:
        raise Rejected(
            "validation_failed",
            [{"pointer": f"/{field}", "code": "required"} for field in sorted(missing)],
        )
    code = body["code"]
    namespace = body.get("namespace", "default")
    def_version = body["def_version"]
    errors = []
    if not token(code, 60):
        errors.append({"pointer": "/code", "code": "invalid_format"})
    if not token(namespace, 60):
        errors.append({"pointer": "/namespace", "code": "invalid_format"})
    if not token(def_version, 20):
        errors.append({"pointer": "/def_version", "code": "invalid_format"})
    if errors:
        raise Rejected("validation_failed", errors)
    scope = scope_tuple(body["scope"]) if "scope" in body else None
    serialized = serialize(body["content"])
    return {
        "code": code,
        "namespace": namespace,
        "def_version": def_version,
        "scope": scope,
        "content": serialized,
    }


def validate_patch_payload(body, serialize=content_text):
    if type(body) is not dict:
        raise Rejected("validation_failed", [{"pointer": "", "code": "invalid_type"}])
    unknown = body.keys() - _PATCH_ALLOWED
    if unknown:
        raise Rejected(
            "field_not_permitted",
            [{"pointer": f"/{field}", "code": "not_permitted"} for field in sorted(unknown)],
        )
    if "content" not in body:
        raise Rejected("validation_failed", [{"pointer": "/content", "code": "required"}])
    return serialize(body["content"])


def validate_decision_payload(body):
    if type(body) is not dict:
        raise Rejected("validation_failed", [{"pointer": "", "code": "invalid_type"}])
    unknown = body.keys() - {"reason"}
    if unknown:
        raise Rejected(
            "field_not_permitted",
            [{"pointer": f"/{field}", "code": "not_permitted"} for field in sorted(unknown)],
        )
    reason = body.get("reason")
    if type(reason) is not dict:
        raise Rejected("validation_failed", [{"pointer": "/reason", "code": "required"}])
    unknown_reason = reason.keys() - _REASON_ALLOWED
    if unknown_reason:
        raise Rejected(
            "field_not_permitted",
            [{"pointer": f"/reason/{field}", "code": "not_permitted"} for field in sorted(unknown_reason)],
        )
    code = reason.get("code")
    if not token(code, 64):
        raise Rejected("validation_failed", [{"pointer": "/reason/code", "code": "invalid_format"}])
    if "note" in reason and not _clean_text(reason["note"], limit=1000):
        raise Rejected("validation_failed", [{"pointer": "/reason/note", "code": "invalid_value"}])
    return code, reason["note"].strip() if "note" in reason else None


def fingerprint(content):
    return sha256(content.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Skill:
    id: str
    tenant_id: str
    scope: tuple
    code: str
    namespace: str
    def_version: str
    content: str
    drafted_by: str
    kind: str = "skills"
    supersedes_id: str | None = None
    version: int = 1
    status: str = "draft"
    content_sha256: str | None = None
    approved_by: str | None = None

    @property
    def etag(self):
        return f'"{self.id}:{self.version}"'

    def projection(self, request_id):
        return {
            "id": self.id,
            "kind": self.kind,
            "scope": scope_json(self.scope),
            "code": self.code,
            "namespace": self.namespace,
            "def_version": self.def_version,
            "status": self.status,
            "content": loads(self.content),
            "content_sha256": self.content_sha256,
            "drafted_by": self.drafted_by,
            "approved_by": self.approved_by,
            "supersedes_id": self.supersedes_id,
            "version": self.version,
            "meta": {
                "privacy_level": "L2",
                "synthetic": True,
                "request_id": request_id,
            },
        }
