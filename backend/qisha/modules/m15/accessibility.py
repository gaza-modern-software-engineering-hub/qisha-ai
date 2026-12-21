"""S2-BL-031 accessibility presentation metadata (backend contract).

No compliance-level claim is made anywhere in this module. Status is
never conveyed by color alone: every state carries text plus a
non-color indicator, and accessible names never embed protected
values or withheld reasons.
"""
import re

from .catalog import STATUSES

INDICATORS = {
    "available": "check", "unavailable": "dash",
    "withheld": "lock", "abstained": "pause", "unclear": "question",
    "pending_reviewer": "clock", "needs_re_review": "refresh",
    "stale": "clock", "current": "check", "superseded": "archive",
    "quarantined": "shield", "not_a_certificate": "info",
    "descriptive_not_causal": "info", "no_approved_target": "dash",
    "insufficient_evidence": "dash", "raw_units_only": "info",
    "empty": "info", "validated": "check",
    "committed": "check", "rejected": "cross", "duplicate": "copy",
}
_BIDI_TOKEN = re.compile(
    r"(\d{4}-\d{2}-\d{2}|[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+|"
    r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?\s*(?:pp|%|٪)?|"
    r"[+-]?\d+(?:[.,٫]\d+)?\s*(?:pp|%|٪)?)")


def status_presentation(status, locale):
    if status not in STATUSES or locale not in ("ar", "en"):
        raise ValueError("status_unsupported")
    label = STATUSES[status][locale]
    return {"status": status, "label": label,
            "indicator": INDICATORS[status],
            "aria_label": label, "color_only": False}


def bidi_segments(text):
    """Split mixed text; identifiers/numbers/units stay LTR-isolated."""
    if not isinstance(text, str) or not text:
        raise ValueError("text_required")
    segments, pos = [], 0
    for match in _BIDI_TOKEN.finditer(text):
        if match.start() > pos:
            segments.append({"text": text[pos:match.start()],
                             "direction": "auto", "isolate": False})
        segments.append({"text": match.group(0), "direction": "ltr",
                         "isolate": True})
        pos = match.end()
    if pos < len(text):
        segments.append({"text": text[pos:], "direction": "auto",
                         "isolate": False})
    return segments


def journey_matrix():
    """Future manual-evidence matrix; nothing here claims a pass."""
    checks = ("keyboard", "focus_visible", "screen_reader",
              "grayscale", "bidi", "units", "contrast",
              "zoom_200_390px", "touch_target")
    return {journey: {locale: {check: "NOT RUN" for check in checks}
                      for locale in ("ar", "en")}
            for journey in ("UJ-01", "UJ-02", "UJ-03", "UJ-04",
                            "UJ-05", "UJ-06", "UJ-07", "UJ-08")}
