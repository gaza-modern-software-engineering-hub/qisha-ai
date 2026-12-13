"""Field classification shared by measurement jobs and import validation."""

import unicodedata


_ARABIC_FIELD_FOLD = str.maketrans("أإآٱىة", "اااايه", "ـ")


def field_key(value: str) -> str:
    """Normalize field names for matching policy aliases."""
    normalized = unicodedata.normalize("NFKC", value).casefold().translate(_ARABIC_FIELD_FOLD)
    return "".join(
        str(unicodedata.decimal(char)) if char.isdecimal() else char
        for char in normalized
        if char not in "_-" and not char.isspace() and not unicodedata.combining(char)
    )


# W04-03 API-F-03 identifies model metadata. ADR-018 and FR-046 exclude
# predictive inputs. Explicit aliases preserve ordinary measurement fields.
_PREDICTIVE_FIELD_KEYS = frozenset(map(field_key, (
    "confidence", "confidence_score", "model_confidence", "model", "model_score",
    "suggestion", "prediction", "prediction_score", "prediction_probability",
    "prediction_confidence", "predictive_score", "predicted_outcome",
    "predicted_score", "predicted_probability", "risk_score", "dropout_probability",
    "dropout_risk",
)))


def is_predictive_field(normalized_key: str) -> bool:
    """Classify a field key normalized by field_key."""
    return normalized_key in _PREDICTIVE_FIELD_KEYS
