"""Exact affine conversions through metres, kilograms, seconds and kelvin."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING

from lynx_core.math_parser import literal
from lynx_core.memory_text import fold
from lynx_core.turn_types import FailureKind, TurnFailure, Verification

if TYPE_CHECKING:
    from lynx_core.calculation import MathResult


@dataclass(frozen=True)
class Unit:
    dimension: str
    symbol: str
    factor: Fraction
    offset: Fraction

    def to_standard(self, value: Fraction) -> Fraction:
        result = value * self.factor + self.offset
        if self.dimension == "temperature" and result < 0:
            raise TurnFailure(FailureKind.DOMAIN, "Temperature is below absolute zero.")
        return result


def _units() -> dict[str, Unit]:
    units = {}
    for dimension, symbol, factor, offset, aliases in (
        ("length", "m", "1", "0", "meter meters metre metres"),
        ("length", "km", "1000", "0", "kilometer kilometers kilometre kilometres"),
        ("length", "Mm", "1000000", "0", "megameter megameters megametre megametres"),
        ("length", "cm", "0.01", "0", "centimeter centimeters centimetre centimetres santimetre"),
        ("length", "mm", "0.001", "0", "millimeter millimeters millimetre millimetres milimetre"),
        ("length", "in", "0.0254", "0", "inch inches inc"),
        ("length", "ft", "0.3048", "0", "foot feet"),
        ("length", "yd", "0.9144", "0", "yard yards"),
        ("length", "mi", "1609.344", "0", "mile miles mil"),
        ("mass", "kg", "1", "0", "kilogram kilograms kilo"),
        ("mass", "g", "0.001", "0", "gram grams"),
        ("mass", "mg", "0.000001", "0", "milligram milligrams miligram"),
        ("mass", "Mg", "1000", "0", "megagram megagrams"),
        ("mass", "lb", "0.45359237", "0", "lbs pound pounds libre"),
        ("mass", "oz", "0.028349523125", "0", "ounce ounces"),
        ("mass", "t", "1000", "0", "tonne tonnes ton"),
        ("time", "s", "1", "0", "second seconds sec secs saniye sn"),
        ("time", "ms", "0.001", "0", "millisecond milliseconds milisaniye"),
        ("time", "Ms", "1000000", "0", "megasecond megaseconds megasaniye"),
        ("time", "min", "60", "0", "minute minutes mins dakika dk"),
        ("time", "h", "3600", "0", "hour hours hr hrs saat"),
        ("time", "d", "86400", "0", "day days gun"),
        ("temperature", "K", "1", "0", "k kelvin"),
        ("temperature", "°C", "1", "273.15", "°c c celsius santigrat"),
        ("temperature", "°F", "5/9", "45967/180", "°f f fahrenheit"),
    ):
        unit = Unit(dimension, symbol, Fraction(factor), Fraction(offset))
        for key in [symbol, *aliases.split()]:
            units[key] = unit
    return units


UNITS = _units()
AREA_UNITS = frozenset({"mm", "cm", "m", "km", "Mm"})
_CASE_SENSITIVE = {
    key.lower() for key, unit in UNITS.items() if UNITS.get(key.lower()) != unit
}


def fold_units(text: str) -> str:
    """Fold words, preserving symbols whose case distinguishes physical scales."""
    def word(match: re.Match[str]) -> str:
        name = fold(match[0])
        # Turkish questions may attach the copula directly to a symbol.
        base = re.sub(r"(?:dir|dur|tir|tur)$", "", name)
        if base in _CASE_SENSITIVE:
            return match[0][:len(base)] + name[len(base):]
        return name

    return re.sub(r"[^\W\d_]+", word, unicodedata.normalize("NFKC", text))


def turkish_unit(name: str, endings: tuple[str, ...]) -> str:
    """Strip a case ending only from a known full unit name in a çevir request."""
    if name not in UNITS:
        for ending in endings:
            base = name.removesuffix(ending)
            if len(base) >= 3 and base in UNITS:
                return base
    return name


def _conversion_unit(name: str) -> Unit:
    unit = UNITS.get(name.removesuffix("^2"))
    if not unit:
        raise TurnFailure(FailureKind.UNSUPPORTED,
                          "Unsupported unit. Use length, area, mass, time or temperature.")
    if name.endswith("^2"):
        if unit.symbol not in AREA_UNITS:
            raise TurnFailure(FailureKind.UNSUPPORTED, "Use a square metric length unit for area.")
        return Unit("area", unit.symbol + "²", unit.factor**2, Fraction(0))
    return unit


def convert(expression: str) -> MathResult:
    from lynx_core.calculation import MathResult, numeric_detail

    number, source, target = expression.split()
    target = re.sub(r"(dir|dur|tir|tur)$", "", target)
    before, after = _conversion_unit(source), _conversion_unit(target)
    if before.dimension != after.dimension:
        raise TurnFailure(FailureKind.DOMAIN, "Those units measure different dimensions.")
    original = literal(number.replace(",", "."))
    standard = before.to_standard(original)
    result = (standard - after.offset) / after.factor
    if (result * after.factor + after.offset - before.offset) / before.factor != original:
        raise TurnFailure(FailureKind.DOMAIN, "Unit round-trip check failed.")
    numeric = str(result) if result.denominator == 1 else f"{float(result):.12g}"
    detail = numeric_detail(f"{number} {before.symbol}", str(result), numeric, after.symbol)
    return MathResult(str(result), detail, Verification.VERIFIED,
                      f"Checked {before.dimension} and reverse conversion.", numeric)
