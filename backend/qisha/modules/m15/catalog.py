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
DIAGNOSTICS = {
    "EX-AMBIGUOUS-DECIMAL": {"ar": "قيمة عشرية غامضة؛ راجع الفاصل العشري",
                             "en": "Ambiguous decimal value; check the decimal separator"},
    "EX-CONFLICT-QUARANTINE": {"ar": "تعارض محجور حتى قرار مراجع مستقل",
                               "en": "Conflicting record quarantined pending independent review"},
    "EX-DUP-IDENTICAL": {"ar": "سجل مكرر مطابق تم دمجه",
                         "en": "Identical duplicate record collapsed"},
    "EX-INVALID-RANGE": {"ar": "القيمة خارج المدى المسموح",
                         "en": "Value is outside the permitted range"},
    "EX-MISSING-POST": {"ar": "قياس ما بعد التدريب مفقود",
                        "en": "Post-training measurement is missing"},
    "EX-MISSING-PRE": {"ar": "قياس ما قبل التدريب مفقود",
                       "en": "Pre-training measurement is missing"},
    "EX-NOT-ELIGIBLE": {"ar": "السجل غير مؤهل لهذا القياس",
                        "en": "Record is not eligible for this measurement"},
    "IMP-REJ-CONFUSABLE-HEADER": {"ar": "ترويسة ملتبسة مع ترويسة أخرى",
                                  "en": "Header is confusable with another header"},
    "IMP-REJ-CONTROL-CHARS": {"ar": "يحتوي الملف على رموز تحكم غير مسموحة",
                              "en": "File contains disallowed control characters"},
    "IMP-REJ-DUPLICATE-HEADER": {"ar": "ترويسة مكررة في الملف",
                                 "en": "Duplicate header in the file"},
    "IMP-REJ-EMPTY": {"ar": "الملف فارغ", "en": "File is empty"},
    "IMP-REJ-ENCODING": {"ar": "ترميز الملف غير صالح",
                         "en": "File encoding is invalid"},
    "IMP-REJ-FORMAT": {"ar": "صيغة الملف غير مطابقة للقالب",
                       "en": "File format does not match the template"},
    "IMP-REJ-MISSING-REQUIRED-FIELD": {"ar": "حقل مطلوب مفقود",
                                       "en": "A required field is missing"},
    "IMP-REJ-PRIVACY-LEVEL": {"ar": "مستوى خصوصية غير مسموح في هذه الدفعة",
                              "en": "Privacy level is not permitted in this batch"},
    "IMP-REJ-PROHIBITED-FIELD": {"ar": "حقل محظور في الملف",
                                 "en": "Prohibited field in the file"},
    "IMP-REJ-REDACTION-EVIDENCE": {"ar": "دليل التنقيح الخارجي غير متحقق",
                                   "en": "External redaction evidence is not verified"},
    "IMP-REJ-ROW-COUNT-MISMATCH": {"ar": "عدد الصفوف غير مطابق للمتوقع",
                                   "en": "Row count does not match the expected count"},
    "IMP-REJ-SCOPE-MISMATCH": {"ar": "النطاق غير مطابق لنطاق الدفعة",
                               "en": "Scope does not match the batch scope"},
    "IMP-REJ-SIZE-LIMIT": {"ar": "حجم الملف أو الخلية يتجاوز الحد",
                           "en": "File or cell size exceeds the limit"},
    "IMP-REJ-TEMPLATE-MISMATCH": {"ar": "إصدار القالب غير مطابق",
                                  "en": "Template version does not match"},
    "IMP-REJ-TENANT-MISMATCH": {"ar": "المؤسسة غير مطابقة لمؤسسة الدفعة",
                                "en": "Institution does not match the batch institution"},
    "IMP-REJ-TYPED-ROW-CONTRACT": {"ar": "صف لا يطابق عقد الأنواع",
                                   "en": "Row does not match the typed contract"},
    "IMP-REJ-UNDECLARED-FIELD": {"ar": "حقل غير معلن في القالب",
                                 "en": "Field is not declared in the template"},
    "IMP-ROW-ATTEMPT-INVALID": {"ar": "رقم المحاولة غير صالح",
                                "en": "Attempt number is invalid"},
    "IMP-ROW-DATE-AMBIGUOUS": {"ar": "التاريخ غامض؛ حدد الصيغة",
                               "en": "Date is ambiguous; specify the format"},
    "IMP-ROW-DATE-INVALID": {"ar": "التاريخ غير صالح",
                             "en": "Date is invalid"},
    "IMP-ROW-EMPTY": {"ar": "الصف فارغ", "en": "Row is empty"},
    "IMP-ROW-ENUM-INVALID": {"ar": "قيمة الحالة غير مسموحة",
                             "en": "Status value is not permitted"},
    "IMP-ROW-FIELD-COUNT": {"ar": "عدد الحقول غير مطابق للقالب",
                            "en": "Field count does not match the template"},
    "IMP-ROW-TYPE-INVALID": {"ar": "نوع القيمة غير صالح",
                             "en": "Value type is invalid"},
    "IMP-ROW-UNKNOWN-INSTRUMENT": {"ar": "أداة غير معروفة",
                                   "en": "Unknown instrument"},
    "IMP-ROW-UNKNOWN-ITEM": {"ar": "بند غير معروف",
                             "en": "Unknown item"},
    "IMP-ROW-UNKNOWN-OCCURRENCE": {"ar": "مناسبة قياس غير معروفة",
                                   "en": "Unknown measurement occurrence"},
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
        "diagnostics": {k: v[locale] for k, v in DIAGNOSTICS.items()},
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
