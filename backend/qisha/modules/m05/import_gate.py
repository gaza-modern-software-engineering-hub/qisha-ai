"""M05 pre-persistence gate for the L2 synthetic CSV slice of API-I-02."""

import csv
import re
import unicodedata
from collections import Counter
from hashlib import sha256
from io import StringIO
from uuid import UUID


_FIELD_CLASSES = frozenset({"required", "optional", "session_bound", "prohibited"})
_FIELD_TYPES = frozenset({
    "pseudo_id", "code", "integer", "decimal", "enum",
    "iso8601_datetime", "iso8601_date", "text_redacted",
})
_CONTEXT_HEADERS = {
    "tenant_code": "tenant_id", "program_code": "program_id",
    "cohort_code": "cohort_id", "group_code": "group_id",
    "tenant_id": "tenant_id", "program_id": "program_id",
    "cohort_id": "cohort_id", "group_id": "group_id",
    "privacy_level": "privacy_level", "data_level": "privacy_level",
}
_LIMITS = ("max_bytes", "max_rows", "max_columns", "max_cell_chars")
_REDACTION_FAILURE = "IMP-REJ-REDACTION-EVIDENCE"
_ARABIC_HEADER_FOLD = str.maketrans("أإآٱىة", "اااايه", "ـ")
_PSEUDO_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_CODE = re.compile(r"[^\W_][\w.-]*")
_DIGIT = r"[0-9٠-٩۰-۹]"
_NUMBER_ENVELOPE = re.compile(rf"[+-]?{_DIGIT}(?:[0-9٠-٩۰-۹.,٫٬ ]*{_DIGIT})?")
_DATE = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_DATETIME = _DATE + r"T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?(?:Z|[+-][0-9]{2}:[0-9]{2})?"


class TemplateVersionMismatch(Exception):
    """The inspected template version differs from the locked import batch."""


def _header_key(value):
    normalized = unicodedata.normalize("NFKC", value).casefold().translate(_ARABIC_HEADER_FOLD)
    return "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char
        for char in normalized
        if char not in "_-" and not char.isspace() and not unicodedata.combining(char)
    )


# Known aliases supplement the versioned default-deny template. Header keys are
# used for detecting aliases only. Accepted headers must match literally.
_PROHIBITED_KEYS = frozenset(map(_header_key, (
    "name", "full_name", "display_name", "first_name", "last_name",
    "student_name", "student_full_name", "trainee_name", "participant_name",
    "instructor_name", "instructor_full_name", "teacher_name", "teacher_full_name",
    "contact", "contact_details", "contact_email", "contact_phone",
    "email", "email_address", "phone", "phone_number", "mobile", "mobile_number",
    "address", "national_id", "identity_number", "date_of_birth", "dob",
    "age", "gender", "sex", "disability", "ethnicity", "religion",
    "imd", "imd_band", "deprivation_index", "deprivation_decile",
    "اسم", "الاسم", "الاسم_الكامل", "اسم_المتدرب", "اسم_الطالب", "اسم_المدرب",
    "اسم_المدرس", "اسم_المعلم", "البريد_الإلكتروني", "الهاتف", "رقم_الهاتف",
    "رقم_الهوية", "العنوان", "العمر", "الجنس", "تاريخ_الميلاد",
)))


def _reason(code, column_position=None, permitted_header=None):
    return {
        "code": code, "column_position": column_position,
        "permitted_header": permitted_header,
    }


def _rejection(digest, reasons):
    return {
        "status": 422,
        "code": "import_rejected",
        "type": "urn:qisha:problem:import_rejected",
        "title": "Upload rejected",
        "rejection": {
            "source_sha256": digest,
            "reasons": reasons,
            "persisted": {"staged_records": 0, "quarantined": 0, "committed": 0},
        },
    }


def _template_is_usable(template, batch):
    if not isinstance(template, dict) or template.get("status") != "approved":
        return False
    version = template.get("id")
    fields = template.get("fields")
    if (not isinstance(version, str) or not version.strip()
            or template.get("decimal_sep", ".") not in (".", ",")
            or not isinstance(fields, dict) or not fields):
        return False
    if any(type(template[key]) is not int or template[key] < 1
           for key in _LIMITS if key in template):
        return False
    for header, field in fields.items():
        if (not isinstance(header, str) or not _CODE.fullmatch(header)
                or not isinstance(field, dict)):
            return False
        classification = field.get("classification")
        if not isinstance(classification, str) or classification not in _FIELD_CLASSES:
            return False
        if classification == "prohibited" or field.get("sensitivity") == "S4":
            continue
        field_type = field.get("type")
        if not isinstance(field_type, str) or field_type not in _FIELD_TYPES:
            return False
        context_header = header in _CONTEXT_HEADERS
        if context_header != (classification == "session_bound"):
            return False
        if context_header and getattr(batch, _CONTEXT_HEADERS[header]) is None:
            return False
        if field_type == "enum":
            choices = field.get("values")
            if not isinstance(choices, (list, tuple)) or not choices or any(
                not isinstance(choice, str) or not _CODE.fullmatch(choice) for choice in choices
            ):
                return False
    return True


def _prohibited(key, field):
    return (
        key in _PROHIBITED_KEYS
        or key.startswith(("cdrisc", "gses"))
        or field.get("classification") == "prohibited"
        or field.get("sensitivity") == "S4"
    )


def _confusable_header(header):
    if any(unicodedata.category(char).startswith("C") for char in header):
        return True
    scripts = {
        unicodedata.name(char, "").partition(" ")[0]
        for char in header if char.isalpha()
    }
    latin_like = {"LATIN", "GREEK", "CYRILLIC"}
    return len(scripts) > 1 and bool(scripts & latin_like)


def _header_reasons(headers, fields):
    keys = [_header_key(header) for header in headers]
    counts = Counter(keys)
    # A prohibited classification applies to normalized aliases as well.
    denied_keys = {
        _header_key(header) for header, field in fields.items()
        if _prohibited(_header_key(header), field)
    }
    reasons = []
    for position, (header, key) in enumerate(zip(headers, keys), 1):
        if not key:
            code = "IMP-REJ-FORMAT"
        elif _confusable_header(header):
            code = "IMP-REJ-CONFUSABLE-HEADER"
        elif counts[key] > 1:
            code = "IMP-REJ-DUPLICATE-HEADER"
        elif key in denied_keys or _prohibited(key, {}):
            code = "IMP-REJ-PROHIBITED-FIELD"
        elif header not in fields:
            code = "IMP-REJ-UNDECLARED-FIELD"
        else:
            continue
        reasons.append(_reason(code, position))
    for header, field in fields.items():
        if (field["classification"] == "required" and header not in headers
                and _header_key(header) not in denied_keys):
            reasons.append(_reason("IMP-REJ-MISSING-REQUIRED-FIELD", permitted_header=header))
    return reasons


def _cell_has_safe_shape(value, field_type):
    if not value or field_type == "text_redacted":
        return True
    if field_type == "pseudo_id":
        return bool(_PSEUDO_ID.fullmatch(value))
    if field_type in ("code", "enum"):
        return bool(_CODE.fullmatch(value))
    if field_type in ("integer", "decimal"):
        # BR-052 row validation interprets the exact lexeme, including locale,
        # ambiguity and bounds. The gate excludes arbitrary text in these fields.
        return bool(_NUMBER_ENVELOPE.fullmatch(value))
    shape = _DATE if field_type == "iso8601_date" else _DATETIME
    return bool(re.fullmatch(shape, value))


def _inspect_csv(body, template, batch, session_codes):
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        return (), [_reason("IMP-REJ-ENCODING")]
    if any(unicodedata.category(char) == "Cc" and char not in "\r\n\t" for char in text):
        return (), [_reason("IMP-REJ-CONTROL-CHARS")]

    fields = template["fields"]
    with StringIO(text, newline="") as source:
        reader = csv.reader(source, strict=True)
        try:
            headers = next(reader, None)
            if not headers:
                return (), [_reason("IMP-REJ-EMPTY")]
            if len(headers) > template.get("max_columns", len(headers)):
                return (), [_reason("IMP-REJ-SIZE-LIMIT")]
            reasons = _header_reasons(headers, fields)
            if reasons:
                return (), reasons
            rows = []
            trailing_blanks = 0
            for row_number, cells in enumerate(reader, 1):
                if row_number > template.get("max_rows", row_number):
                    return (), [_reason("IMP-REJ-SIZE-LIMIT")]
                if not cells:
                    trailing_blanks += 1
                    continue
                if len(cells) != len(headers):
                    return (), [_reason("IMP-ROW-FIELD-COUNT")]
                for _ in range(trailing_blanks):
                    rows.append(dict.fromkeys(headers, ""))
                trailing_blanks = 0
                staged = {}
                for position, (header, value) in enumerate(zip(headers, cells), 1):
                    if len(value) > template.get("max_cell_chars", len(value)):
                        return (), [_reason("IMP-REJ-SIZE-LIMIT", position)]
                    field = fields[header]
                    if field["classification"] == "session_bound":
                        context_attr = _CONTEXT_HEADERS[header]
                        context_id = getattr(batch, context_attr)
                        expected = (context_id if context_attr == "privacy_level"
                                    else session_codes.get(header, context_id))
                        if value != expected:
                            code = ("IMP-REJ-TENANT-MISMATCH"
                                    if context_attr == "tenant_id"
                                    else "IMP-REJ-SCOPE-MISMATCH")
                            return (), [_reason(code, position)]
                        staged[header] = context_id
                    elif not _cell_has_safe_shape(value, field["type"]):
                        return (), [_reason("IMP-REJ-TYPED-ROW-CONTRACT", position)]
                    else:
                        staged[header] = value
                rows.append(staged)
        except csv.Error:
            return (), [_reason("IMP-REJ-FORMAT")]
    return tuple(rows), []


def _review_binding(reference, batch, template_id, purpose, submitter_id):
    return {
        "id": reference, "tenant_id": batch.tenant_id, "program_id": batch.program_id,
        "cohort_id": batch.cohort_id, "group_id": batch.group_id, "purpose": purpose,
        "template_version_id": template_id, "submitter_id": submitter_id,
    }


def _resolve_verified_review(resolve_review, binding, as_of):
    reference = binding["id"]
    if not isinstance(reference, str):
        return None
    try:
        if str(UUID(reference)) != reference:
            return None
        review = resolve_review(reference)
        if not isinstance(review, dict):
            return None
        custodian = review.get("custodian_id")
        if (
            review.keys() >= binding.keys()
            and all(review[key] == expected for key, expected in binding.items())
            and review.get("state") == "VERIFIED"
            and review.get("authority_current") is True
            and "revoked_at" in review and review["revoked_at"] is None
            and isinstance(custodian, str) and bool(custodian)
            and custodian == custodian.strip() and custodian.isprintable()
            and custodian != binding["submitter_id"]
            and review["reviewed_at"] <= as_of < review["expires_at"]
        ):
            return review
    except Exception:
        # Resolver or timestamp errors are failed evidence, without echoed details.
        return None
    return None


def upload_file(
    *, principal, batch, template, purpose, media_type, read_upload,
    redaction_review_ref, resolve_review, authorize_upload, writes, as_of,
    session_codes=None,
):
    """Use trusted request context, then hand vetted rows to one staging port.

    The caller supplies the server-resolved batch, its exact approved template
    version, optional session codes and an M02 authorizer. The authorizer's
    audit callback buffers policy decisions at this pre-persistence boundary.
    The ingress reader supplies bounded bytes in memory without disk spooling.
    The staging adapter compares template_version_id within its transaction and
    raises TemplateVersionMismatch before writing on a mismatch. For
    reviewed payloads it receives expected_review and must serialize its
    current authority/revocation check with staging, returning False on a
    changed or invalid binding without making any writes.
    """
    policy = authorize_upload(principal=principal, resource=batch, action="C", purpose=purpose)
    if policy.decision == "not_found":
        return {"status": 404, "code": "not_found"}
    if policy.decision == "reauth_required":
        return {"status": 403, "code": "reauth_required"}
    if policy.decision != "permit":
        if policy.reason_code == "unauthenticated":
            return {"status": 401, "code": "unauthenticated"}
        return {"status": 403, "code": "forbidden"}
    if batch.resource_type != "R10" or batch.created_by != principal.user_id:
        return {"status": 404, "code": "not_found"}
    if batch.privacy_level != "L2":
        return {"status": 403, "code": "forbidden"}
    if batch.state != "awaiting_upload" or not _template_is_usable(template, batch):
        return {"status": 409, "code": "conflict"}
    if template.get("format") != "csv" or media_type != "text/csv":
        return {"status": 415, "code": "unsupported_media_type"}

    template_version_id = template["id"]
    fields = template["fields"]
    review_required = any(field.get("type") == "text_redacted" for field in fields.values())
    binding = None
    review = None
    if review_required:
        binding = _review_binding(
            redaction_review_ref, batch, template_version_id, purpose, principal.user_id,
        )
        review = _resolve_verified_review(resolve_review, binding, as_of)

    try:
        body = read_upload()
    except (OSError, ValueError):
        return {"status": 400, "code": "invalid_upload"}
    if type(body) is not bytes:
        return {"status": 400, "code": "invalid_upload"}
    if len(body) > template.get("max_bytes", len(body)):
        return {"status": 413, "code": "IMP-REJ-SIZE-LIMIT"}

    digest = sha256(body).hexdigest()
    if not review_required and redaction_review_ref is not None:
        return _rejection(digest, [_reason(_REDACTION_FAILURE)])
    if review_required and (review is None or review.get("content_sha256") != digest):
        return _rejection(digest, [_reason(_REDACTION_FAILURE)])

    rows, reasons = _inspect_csv(body, template, batch, session_codes or {})
    if reasons:
        return _rejection(digest, reasons)

    stage_args = {
        "batch_id": batch.resource_id, "template_version_id": template_version_id,
        "source_sha256": digest, "rows": rows,
    }
    if review_required:
        expected_review = {**binding, "content_sha256": digest, "custodian_id": review["custodian_id"]}
        if _resolve_verified_review(resolve_review, expected_review, as_of) is None:
            return _rejection(digest, [_reason(_REDACTION_FAILURE)])
        stage_args["expected_review"] = expected_review
    try:
        staged = writes.staging(**stage_args)
    except TemplateVersionMismatch:
        return _rejection(digest, [_reason("IMP-REJ-TEMPLATE-MISMATCH")])
    except Exception:
        # The adapter rolls back staging failures. Never expose its exception.
        return {"status": 503, "code": "staging_unavailable"}
    if staged is False:
        if review_required:
            return _rejection(digest, [_reason(_REDACTION_FAILURE)])
        return {"status": 409, "code": "conflict"}
    return {
        "status": 201, "id": batch.resource_id, "state": "staged",
        "source_sha256": digest, "privacy_level": batch.privacy_level,
        "template_version_id": template_version_id,
    }
