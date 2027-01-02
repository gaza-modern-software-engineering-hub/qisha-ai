"""Operator reason bindings from deployment catalogue 1.1.0."""

from unicodedata import category

_CODES = {"commit": "import_confirmation_recorded", "cancel": "import_cancelled_by_request"}


def import_reason(action, reason):
    return validate_operator_reason(_CODES.get(action), reason)


def validate_operator_reason(code, reason):
    if (code is None or type(reason) is not dict or reason.keys() - {"code", "note"}
            or reason.get("code") != code):
        raise ValueError("invalid import reason")
    note = reason.get("note")
    if "note" in reason and (type(note) is not str or not 0 < len(note) <= 1000
                             or not note.strip() or any(category(c).startswith("C") for c in note)):
        raise ValueError("invalid import reason note")
    return code, note.strip() if note is not None else None
