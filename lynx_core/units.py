"""Exact affine conversions through metres, kilograms, seconds and kelvin."""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction

from lynx_core.calculation import MathResult
from lynx_core.math_parser import literal
from lynx_core.turn_types import FailureKind, TurnFailure, Verification


@dataclass(frozen=True)
class Unit:
    dimension: str
    symbol: str
    factor: Fraction
    offset: Fraction


def _units() -> dict[str, Unit]:
    units = {}
    for dimension, symbol, factor, offset, aliases in (
        ("length", "m", "1", "0", "meter meters metre metres"),
        ("length", "km", "1000", "0", "kilometer kilometers kilometre kilometres"),
        ("length", "cm", "0.01", "0", "centimeter centimeters centimetre centimetres santimetre"),
        ("length", "mm", "0.001", "0", "millimeter millimeters millimetre millimetres milimetre"),
        ("length", "in", "0.0254", "0", "inch inches inc"),
        ("length", "ft", "0.3048", "0", "foot feet"),
        ("length", "yd", "0.9144", "0", "yard yards"),
        ("length", "mi", "1609.344", "0", "mile miles mil"),
        ("mass", "kg", "1", "0", "kilogram kilograms kilo"),
        ("mass", "g", "0.001", "0", "gram grams"),
        ("mass", "mg", "0.000001", "0", "milligram milligrams miligram"),
        ("mass", "lb", "0.45359237", "0", "lbs pound pounds libre"),
        ("mass", "oz", "0.028349523125", "0", "ounce ounces"),
        ("mass", "t", "1000", "0", "tonne tonnes ton"),
        ("time", "s", "1", "0", "second seconds sec secs saniye sn"),
        ("time", "ms", "0.001", "0", "millisecond milliseconds milisaniye"),
        ("time", "min", "60", "0", "minute minutes mins dakika dk"),
        ("time", "h", "3600", "0", "hour hours hr hrs saat"),
        ("time", "d", "86400", "0", "day days gun"),
        ("temperature", "K", "1", "0", "kelvin"),
        ("temperature", "°C", "1", "273.15", "c celsius santigrat"),
        ("temperature", "°F", "5/9", "45967/180", "f fahrenheit"),
    ):
        unit = Unit(dimension, symbol, Fraction(factor), Fraction(offset))
        for key in [symbol.lower(), *aliases.split()]:
            units[key] = unit
    return units


UNITS = _units()


def turkish_unit(name: str, endings: tuple[str, ...]) -> str:
    """Strip a case ending only from a known full unit name in a çevir request."""
    if name not in UNITS:
        for ending in endings:
            base = name.removesuffix(ending)
            if len(base) >= 3 and base in UNITS:
                return base
    return name


def convert(expression: str) -> MathResult:
    number, source, target = expression.split()
    target = re.sub(r"(dir|dur|tir|tur)$", "", target)
    if source not in UNITS or target not in UNITS:
        raise TurnFailure(FailureKind.UNSUPPORTED, "Unsupported unit. Use length, mass, time or temperature.")
    before, after = UNITS[source], UNITS[target]
    if before.dimension != after.dimension:
        raise TurnFailure(FailureKind.DOMAIN, "Those units measure different dimensions.")
    original = literal(number.replace(",", "."))
    standard = original * before.factor + before.offset
    if before.dimension == "temperature" and standard < 0:
        raise TurnFailure(FailureKind.DOMAIN, "Temperature is below absolute zero.")
    result = (standard - after.offset) / after.factor
    if (result * after.factor + after.offset - before.offset) / before.factor != original:
        raise TurnFailure(FailureKind.DOMAIN, "Unit round-trip check failed.")
    numeric = str(result) if result.denominator == 1 else f"{float(result):.12g}"
    detail = f"{number} {before.symbol} = {result} {after.symbol}"
    if result.denominator != 1:
        detail += f" (≈ {numeric} {after.symbol}, up to 12 significant digits)"
    return MathResult(str(result), detail, Verification.VERIFIED,
                      f"Checked {before.dimension} and reverse conversion.", numeric)
