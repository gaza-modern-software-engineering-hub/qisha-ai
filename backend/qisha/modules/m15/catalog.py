"""S2-BL-016 AR/EN message catalog and status/unit dictionary.

Stored values never change with locale; only labels, direction and
digit display change. Withheld reasons never reveal protected detail.
"""
from fractions import Fraction

LOCALES = {"ar": "rtl", "en": "ltr"}
DIGITS = ("western", "arabic_indic")

STATUSES = {
    "available": {"ar": "متاح", "en": "Available"},
    "unavailable": {"ar": "غير متاح", "en": "Unavailable"},
    "withheld": {"ar": "محجوب لحماية الخصوصية",
                 "en": "Suppressed for privacy"},
    "abstained": {"ar": "امتناع عن التوصية", "en": "Abstained"},
    "unclear": {"ar": "غير واضح", "en": "Unclear"},
    "pending_reviewer": {"ar": "بانتظار مراجع", "en": "Pending reviewer"},
    "needs_re_review": {"ar": "يتطلب إعادة مراجعة",
                        "en": "Needs re-review"},
    "stale": {"ar": "قديم بانتظار إعادة الحساب", "en": "Stale"},
    "current": {"ar": "حالي", "en": "Current"},
    "superseded": {"ar": "مستبدَل", "en": "Superseded"},
    "quarantined": {"ar": "محجور حتى قرار مراجع مستقل",
                    "en": "Quarantined pending independent review"},
    "not_a_certificate": {
        "ar": "هذا السجل ليس شهادة؛ الشهادات تصدرها المؤسسة",
        "en": "This record is not a certificate; certificates are "
              "issued by the institution"},
    "descriptive_not_causal": {"ar": "وصفي لا سببي",
                               "en": "Descriptive, not causal"},
    "no_approved_target": {"ar": "لا هدف معتمد",
                           "en": "No approved target"},
    "insufficient_evidence": {"ar": "دليل غير كافٍ",
                              "en": "Insufficient evidence"},
    "raw_units_only": {"ar": "وحدات خام فقط", "en": "Raw units only"},
    "empty": {"ar": "لا توجد عناصر بعد", "en": "No items yet"},
    "validated": {"ar": "تم التحقق", "en": "Validated"},
    "committed": {"ar": "مُثبت", "en": "Committed"},
    "rejected": {"ar": "مرفوض", "en": "Rejected"},
    "duplicate": {"ar": "مكرر", "en": "Duplicate"},
}
UNITS = {
    "pp": {"ar": "نقطة مئوية (pp)", "en": "percentage points (pp)",
           "symbol": "pp"},
    "percent": {"ar": "بالمئة", "en": "percent", "symbol": "%"},
    "raw": {"ar": "وحدة خام", "en": "raw unit", "symbol": "raw"},
}
MESSAGES = {
    "error.forbidden": {"ar": "غير مسموح", "en": "Forbidden"},
    "error.not_found": {"ar": "غير موجود", "en": "Not found"},
    "error.validation": {"ar": "تحقق من المدخلات",
                         "en": "Check the input"},
    "error.unauthenticated": {"ar": "يلزم تسجيل الدخول",
                              "en": "Sign-in required"},
}
_INDICATORS = {
    "available": "check", "unavailable": "dash", "withheld": "lock",
    "abstained": "pause", "unclear": "question",
    "pending_reviewer": "clock", "needs_re_review": "refresh",
    "stale": "hourglass", "current": "check",
    "superseded": "archive", "quarantined": "shield",
    "not_a_certificate": "info", "descriptive_not_causal": "info",
    "no_approved_target": "dash", "insufficient_evidence": "dash",
    "raw_units_only": "info", "empty": "info", "validated": "check",
    "committed": "check", "rejected": "cross", "duplicate": "copy",
}
JOURNEYS = ("UJ-01", "UJ-02", "UJ-03", "UJ-04",
            "UJ-05", "UJ-06", "UJ-07", "UJ-08")


def catalog(locale):
    if locale not in LOCALES:
        raise ValueError("locale_unsupported")
    return {
        "locale": locale,
        "direction": LOCALES[locale],
        "statuses": {k: v[locale] for k, v in STATUSES.items()},
        "status_presentation": {
            k: {"label": v[locale], "aria_label": v[locale],
                "indicator": _INDICATORS.get(k, "info"),
                "color_only": False}
            for k, v in STATUSES.items()},
        "units": {k: {"label": v[locale], "symbol": v["symbol"]}
                  for k, v in UNITS.items()},
        "messages": {k: v[locale] for k, v in MESSAGES.items()},
        "journeys": list(JOURNEYS),
    }


def format_value(value, unit, locale, digits="western"):
    """Display-only formatting; the stored exact value is unchanged."""
    if locale not in LOCALES or unit not in UNITS \
            or digits not in DIGITS:
        raise ValueError("display_unsupported")
    exact = Fraction(value)
    cents = abs(exact) * 100
    rounded = cents.numerator // cents.denominator
    if cents - rounded >= Fraction(1, 2):
        rounded += 1
    sign = "-" if exact < 0 and rounded else ""
    text = f"{sign}{rounded // 100}.{rounded % 100:02d}"
    if digits == "arabic_indic":
        text = text.translate(str.maketrans("0123456789.",
                                            "٠١٢٣٤٥٦٧٨٩٫"))
    symbol = UNITS[unit]["symbol"]
    if locale == "ar" and unit == "percent":
        symbol = "٪"
    return {"value": str(exact), "display": f"{text} {symbol}",
            "unit": unit, "locale": locale,
            "direction": LOCALES[locale]}
