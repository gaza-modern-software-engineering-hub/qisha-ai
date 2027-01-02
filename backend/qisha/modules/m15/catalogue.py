"""The AR/EN message catalogue and status, reason and unit dictionary (FR-044).

Keys are the values the API already returns; a label never replaces the value.
State and reason wording follows W04-07 sections 2.2, 10, 11 and 19. That
wording is a design proposal: the final glossary is still open (OPEN-UX-04).
"""

from .numbers import _UNIT_SUFFIX

LOCALES = ("ar", "en")

_INSUFFICIENT = ("Insufficient evidence", "دليل غير كافٍ")
# code: (English, Arabic)
_TERMS = {
    "unavailable": ("Unavailable", "غير متاح"),
    "insufficient": _INSUFFICIENT,
    "withheld": ("Suppressed for privacy", "محجوب لحماية الخصوصية"),
    "abstained": ("Abstained", "امتناع"),
    "unclear": ("Unclear", "غير واضح"),
    "no_applicable_theme": ("No applicable theme", "لا موضوع منطبق"),
    "pending_reviewer": ("Pending reviewer", "بانتظار مراجع"),
    "rejected": ("Rejected", "مرفوض"),
    "E_ZERO": ("Unavailable: no eligible participants", "غير متاح: لا مؤهلين في النطاق"),
    "K_ZERO": ("Unavailable: no comparable pairs", "غير متاح: لا أزواج قابلة للمقارنة"),
    "V_ZERO": ("Unavailable: no valid target-linked post evidence",
               "غير متاح: لا دليل بعدي صالح مرتبط بهدف"),
    "NO_APPROVED_TARGET": ("Unavailable: no approved target", "غير متاح: لا هدف معتمد"),
    "CALCULATION_FAILED": ("Unavailable: calculation failed", "غير متاح: تعذر الحساب"),
    "COMPARISON_LIMIT": ("Unavailable: too many imports to compare", "غير متاح: عدد الاستيرادات أكبر من حد المقارنة"),
    "NO_VALID_ITEM": _INSUFFICIENT,
    "INSUFFICIENT_COVERAGE": _INSUFFICIENT,
    "NO_APPROVED_MAPPING": _INSUFFICIENT,
    "ATTEMPT_POLICY_UNRESOLVED": _INSUFFICIENT,
    "competency_review_completed": ("Competency review completed", "اكتملت مراجعة الكفاءة"),
    "competency_judgement_not_met": ("Reviewer judged the competency not met", "حكم المراجع بعدم تحقق الكفاءة"),
    "SYNTHETIC_VERIFICATION": ("Synthetic verification data, not institutional competency",
                               "بيانات تحقق اصطناعية وليست كفاءة مؤسسية"),
    "UNSUPPORTED_MEASUREMENT_TYPE": ("Unsupported measurement type", "القياس غير مدعوم"),
    # Review and loop reasons of C-06 and C-10, in the approved wording of
    # m15.decision_loop_reason 1.0.0 (PR55-reason-codes-approval).
    "REV-EVIDENCE-SUPPORTS": ("The evidence supports the draft", "الدليل يدعم المسودة"),
    "REV-SCOPE-NARROWED": ("Scope narrowed", "تضييق النطاق"),
    "REV-WORDING-CLARIFIED": ("Wording clarified", "توضيح الصياغة"),
    "REV-EVIDENCE-INSUFFICIENT": ("The evidence is not sufficient", "الدليل غير كافٍ"),
    "REV-FEEDBACK-CONTRADICTS": ("Feedback evidence does not support the draft",
                                 "دليل التغذية الراجعة لا يدعم المسودة"),
    "REV-NOT-APPLICABLE": ("Not applicable to this group", "لا تنطبق على هذه المجموعة"),
    "REV-ALREADY-ADDRESSED": ("Already addressed", "تمت معالجتها مسبقًا"),
    "LOOP-FOLLOWUP-RECORDED": ("Follow-up recorded", "تم تسجيل المتابعة"),
    "LOOP-DRAFT-REJECTED": ("Draft rejected, no action follows", "رُفضت المسودة ولا يتبعها إجراء"),
    "LOOP-NO-ACTION-NEEDED": ("No corrective action needed", "لا حاجة إلى إجراء تصحيحي"),
    "LOOP-DECISION-RECONSIDERED": ("Decision needs reconsideration", "القرار يحتاج إلى إعادة نظر"),
    "LOOP-ESCALATED-REVIEW": ("Reopened after escalation", "أُعيد الفتح بعد التصعيد"),
    # Percentages and points use the exact suffixes of the server's display text.
    **{unit: tuple(_UNIT_SUFFIX[locale][unit].strip() for locale in ("en", "ar")) for unit in ("pct", "pp")},
    "raw": ("raw units", "وحدات خام"),
}

# Titles for the sanitized codes of W04-03 section 4.3, in the wording already served.
PROBLEM_TITLES = {
    "malformed_request": ("Invalid request", "طلب غير صالح"),
    "unknown_parameter": ("Unknown parameter", "معامل غير معروف"),
    "unauthenticated": ("Authentication required", "المصادقة مطلوبة"),
    "invalid_credentials": ("Invalid credentials", "بيانات الدخول غير صحيحة"),
    "forbidden": ("Access denied", "الوصول مرفوض"),
    "csrf_rejected": ("CSRF validation failed", "فشل التحقق من CSRF"),
    "reauth_required": ("Reauthentication required", "إعادة المصادقة مطلوبة"),
    "not_found": ("Not found", "غير موجود"),
    "method_not_allowed": ("Method not allowed", "الطريقة غير مسموحة"),
    "payload_too_large": ("Request too large", "الطلب كبير جداً"),
    "unsupported_media_type": ("Unsupported media type", "نوع المحتوى غير مدعوم"),
    "validation_failed": ("Validation failed", "فشل التحقق"),
    "field_not_permitted": ("Field not permitted", "الحقل غير مسموح"),
    "rate_limited": ("Too many requests", "طلبات كثيرة جدًا"),
    "unavailable": ("Service unavailable", "الخدمة غير متاحة"),
}


def message_catalogue(locale):
    """Return the closed MessageCatalog projection for one language."""
    if locale not in LOCALES:
        raise ValueError("Unsupported catalogue locale")
    index = int(locale == "ar")
    return {
        "locale": locale,
        "messages": {f"problem.{code}": title[index] for code, title in PROBLEM_TITLES.items()},
        "status_dictionary": {code: label[index] for code, label in _TERMS.items()},
    }
