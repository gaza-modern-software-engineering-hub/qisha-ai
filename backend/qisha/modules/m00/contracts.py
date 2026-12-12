"""Exact arithmetic and canonical rational transport for measurement values."""

import operator
import re
from dataclasses import dataclass
from fractions import Fraction


_WIRE_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:/[1-9][0-9]*)?")


@dataclass(frozen=True, order=True, init=False)
class ExactNumber:
    """Reduced rational that never coerces floats or booleans."""

    _value: Fraction

    def __init__(self, numerator: int, denominator: int = 1):
        if type(numerator) is not int or type(denominator) is not int:
            raise TypeError("Exact numbers require integer numerator and denominator")
        object.__setattr__(self, "_value", Fraction(numerator, denominator))

    @property
    def numerator(self) -> int:
        return self._value.numerator

    @property
    def denominator(self) -> int:
        return self._value.denominator

    @classmethod
    def from_wire(cls, text: str) -> "ExactNumber":
        if not isinstance(text, str):
            raise TypeError("Exact wire values must be strings")
        if _WIRE_NUMBER.fullmatch(text) is None:
            raise ValueError("Invalid exact wire value")
        value = cls(*map(int, text.split("/")))
        if value.to_wire() != text:
            raise ValueError("Exact wire value must be canonical")
        return value

    def to_wire(self) -> str:
        return str(self._value)

    def _combine(self, other, operation):
        if not isinstance(other, ExactNumber):
            return NotImplemented
        result = operation(self._value, other._value)
        return ExactNumber(result.numerator, result.denominator)

    def __add__(self, other):
        return self._combine(other, operator.add)

    def __sub__(self, other):
        return self._combine(other, operator.sub)

    def __mul__(self, other):
        return self._combine(other, operator.mul)

    def __truediv__(self, other):
        return self._combine(other, operator.truediv)

    def __neg__(self) -> "ExactNumber":
        return ExactNumber(-self.numerator, self.denominator)
