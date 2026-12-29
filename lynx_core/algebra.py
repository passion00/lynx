"""Real, bounded symbolic operations. Imported only by the isolated math worker."""

from __future__ import annotations

import math
import re
from dataclasses import asdict
from fractions import Fraction

import sympy as sp

from lynx_core.calculation import MathKind, MathRequest, MathResult, numeric_detail
from lynx_core.math_parser import MAX_OUTPUT, Parser, limit
from lynx_core.math_values import (
    C,
    SYMBOLS,
    X,
    Expression,
    decimal,
    domain,
    finite,
    recompute,
    show,
    unsupported,
)
from lynx_core.turn_types import FailureKind, TurnFailure, Verification


def _number(text: str) -> sp.Expr:
    return Expression().parse(text)


def _numeric(text: str, unit: str) -> MathResult:
    tree = Parser(text).parse()
    value = Expression().build(tree)
    result = show(value)
    approximate = decimal(value)
    line = numeric_detail(text, result, approximate, unit)
    try:
        other = recompute(tree)
        if isinstance(other, Fraction) and value.is_Rational:
            agrees = other == Fraction(int(value.p), int(value.q))
        else:
            agrees = math.isclose(float(other), float(value), rel_tol=1e-10, abs_tol=1e-12)
    except (ArithmeticError, ValueError, TypeError):
        return MathResult(result, line, Verification.INCONCLUSIVE,
                          "Independent approximation unavailable.", approximate)
    if not agrees:
        return MathResult(result, line, Verification.CONTRADICTED,
                          "Independent calculation disagrees. Check precision and input.")
    return MathResult(result, line, Verification.VERIFIED, "Independent calculation agrees.", approximate)


def _variable(expr: Expression, stated: str) -> sp.Symbol:
    if len(expr.symbols) > 1:
        raise unsupported("Use one variable. Supply values for any free parameters.")
    if stated and stated not in {"x", "y", "z", "t"}:
        raise unsupported("Use one real variable among x, y, z and t.")
    if stated and expr.symbols and SYMBOLS[stated] not in expr.symbols:
        raise TurnFailure(FailureKind.AMBIGUOUS,
                          "Which variable should I use? The expression and supplied variable differ.")
    return SYMBOLS[stated] if stated else next(iter(expr.symbols), X)


def _zero_status(error: sp.Expr) -> Verification:
    if error.is_zero is None:
        return Verification.INCONCLUSIVE
    return Verification.VERIFIED if error.is_zero else Verification.CONTRADICTED


def _equation(request: MathRequest) -> MathResult:
    text = request.expression
    if text.count("=") != 1:
        raise TurnFailure(FailureKind.MISSING, "What are the two sides of the equation?")
    expr = Expression("xyzt")
    left, right = (expr.parse(part.strip()) for part in text.split("="))
    variable = _variable(expr, request.variable)
    residual = left - right
    note = expr.domain_note()
    if request.candidate:
        if not expr.symbols:
            raise unsupported("A substitution requires a variable in the equation.")
        proposed = _number(request.candidate)
        if not expr.permits({variable: proposed}):
            raise domain("The proposed value is excluded from the original domain.")
        error = finite(sp.simplify(residual.subs(variable, proposed)))
        state = _zero_status(error)
        return MathResult(show(proposed), f"{text} at {variable} = {show(proposed)}.{note}",
                          state, f"Substitution gives residual {show(error)}. {state.value.capitalize()}.")
    if not expr.symbols and not request.variable:
        error = finite(sp.simplify(residual))
        state = _zero_status(error)
        return MathResult(state.value, f"{text}. Left = {show(left)}, right = {show(right)}.",
                          state, f"Difference = {show(error)}. {state.value.capitalize()}.")
    if not expr.symbols:
        # A constant equation with a requested unknown is a solution-set
        # question, distinct from a bare check of equality.
        text = f"{text} (solving for {variable})"
    numerator = sp.together(residual).as_numer_denom()[0]
    if not numerator.is_polynomial(variable) or sp.degree(numerator, variable) > 4:
        raise unsupported("Solve supports one real variable and polynomial numerators through degree 4.")
    if numerator == 0 or sp.expand(numerator) == 0:
        values = "all positive real numbers" if request.positive else "all real numbers"
        return MathResult(values, f"{text} holds for {values} in the original domain.{note}",
                          Verification.VERIFIED, "The residual simplifies to zero.")
    roots = sp.solveset(numerator, variable, domain=sp.S.Reals)
    if not isinstance(roots, sp.FiniteSet) and roots != sp.EmptySet:
        raise unsupported("Could not isolate a finite set of real roots.")
    valid = []
    for root in roots:
        if not expr.permits({variable: root}) or (request.positive and not root.is_positive):
            continue
        if sp.simplify(residual.subs(variable, root)) != 0:
            raise unsupported("Could not confirm every root by substitution.")
        valid.append(root)
    qualifier = "positive real" if request.positive else "real"
    if not valid:
        return MathResult("no solution", f"{text} has no {qualifier} solution.{note}",
                          Verification.UNCHECKED)
    result = ", ".join(show(root) for root in valid)
    line = f"{text} → {variable} = {result} ({qualifier} roots).{note}"
    return MathResult(result, line, Verification.VERIFIED,
                      "Substitution into the original equation gives zero residual for each root.",
                      decimal(valid[0]) if len(valid) == 1 else "")


def _symbolic(request: MathRequest) -> MathResult:
    expr = Expression("xyzt")
    original = expr.parse(request.expression)
    variable = _variable(expr, request.variable)
    note = expr.domain_note()
    if request.kind in (MathKind.FACTOR, MathKind.SIMPLIFY):
        result = (sp.factor(original) if request.kind == MathKind.FACTOR
                  else sp.simplify(original))
        same = sp.simplify(result - original) == 0
        return MathResult(show(result), f"{request.expression} = {show(result)}.{note}",
                          Verification.VERIFIED if same else Verification.INCONCLUSIVE,
                          "Difference simplifies to zero." if same else "Equivalence not established.")
    if request.kind == MathKind.DERIVATIVE:
        point = _number(request.at) if request.at else None
        if point is not None:
            expr.require_interior(variable, point)
        derivative = finite(sp.diff(original, variable))
        if derivative.has(sp.Derivative, sp.DiracDelta):
            raise unsupported("Could not evaluate an ordinary derivative on this domain.")
        denominator = sp.together(derivative).as_numer_denom()[1]
        if denominator.has(variable):
            expr.require(sp.Ne(denominator, 0), "The derivative has a zero denominator.")
            note = expr.domain_note()
        line = f"d/d{variable} ({request.expression}) = {show(derivative)}.{note}"
        if point is None:
            if derivative.has(sp.sign, sp.Piecewise):
                raise unsupported("Specify a point to check a derivative with possible corners.")
            if any(isinstance(test, sp.GreaterThan) for test in expr.conditions):
                return MathResult(show(derivative), line, Verification.UNCHECKED,
                                  "The formula applies only on the interior of the real domain.")
            if original.is_polynomial(variable) and sp.degree(original, variable) <= 20:
                # Compare the coefficients to the power rule independently.
                rebuilt = sum(i * coefficient * variable ** (i - 1)
                              for i, coefficient in enumerate(
                                  reversed(sp.Poly(original, variable).all_coeffs())) if i)
                if sp.expand(rebuilt - derivative) == 0:
                    return MathResult(show(derivative), line, Verification.VERIFIED,
                                      "Checked each coefficient with the power rule.")
            return MathResult(show(derivative), line, Verification.UNCHECKED)
        if not expr.permits({variable: point}):
            raise domain("The derivative is undefined at this point.")
        value = finite(derivative.subs(variable, point))
        line += f" At {variable} = {show(point)}, the value is {show(value)}."
        # A two-sided difference quotient also detects cusps such as abs(x) at 0.
        delta = sp.Symbol("h", real=True)
        quotient = (original.subs(variable, point + delta) - original.subs(variable, point)) / delta
        limits = [sp.limit(quotient, delta, 0, dir=side) for side in ("-", "+")]
        if not all(sp.simplify(test - value) == 0 for test in limits):
            raise domain("A two-sided derivative could not be confirmed at this point.")
        return MathResult(show(value), line, Verification.VERIFIED,
                          "Both difference quotient limits agree.", decimal(value))
    if original.count_ops() > 32 or original.has(sp.Abs, sp.sign):
        raise unsupported("Use a short elementary integrand.")
    if original.is_polynomial(variable) and sp.degree(original, variable) > 20:
        raise limit("Polynomial integrals are limited to degree 20.")
    primitive = sp.integrate(original, variable)
    elementary = (sp.sin, sp.cos, sp.tan, sp.log, sp.exp, sp.atan, sp.asin, sp.acos)
    if primitive.has(sp.Integral, sp.Piecewise, sp.RootSum) or any(
        atom.func not in elementary for atom in primitive.atoms(sp.Function)
    ):
        raise unsupported("No supported elementary antiderivative was found.")
    if sp.simplify(sp.diff(primitive, variable) - original) != 0:
        raise unsupported("Could not verify the antiderivative.")
    line = f"∫ ({request.expression}) d{variable}"
    check = "Differentiating the antiderivative recovers the integrand."
    if not original.has(sp.log):
        primitive = primitive.xreplace({
            atom: sp.log(sp.Abs(atom.args[0])) for atom in primitive.atoms(sp.log)
            if atom.args[0].is_real is True and atom.args[0].has(variable)
        })
    if not (request.lower or request.upper):
        result = show(primitive) + " + C"
        return MathResult(result, f"{line} = {result}. C is arbitrary on each interval.{note}",
                          Verification.VERIFIED, check)
    if not (request.lower and request.upper):
        raise TurnFailure(FailureKind.MISSING, "What are the two integration bounds?")
    lower, upper = _number(request.lower), _number(request.upper)
    interval = sp.Interval(min(lower, upper), max(lower, upper))
    allowed = sp.calculus.util.continuous_domain(original, variable, sp.S.Reals)
    for condition in expr.conditions:
        allowed = allowed.intersect(condition.as_set())
    if interval.is_subset(allowed) is not True:
        raise domain("The integrand must be defined and continuous across both bounds.")
    result = finite(sp.simplify(primitive.subs(variable, upper) - primitive.subs(variable, lower)))
    return MathResult(show(result), f"{line} from {show(lower)} to {show(upper)} = {show(result)}.{note}",
                      Verification.VERIFIED, check, decimal(result))


def _ode(request: MathRequest, correct: bool) -> MathResult:
    text = request.expression
    match = re.fullmatch(r"y'\s*([+-][^=]+)?\s*=\s*([^=]+)", text)
    if not match:
        raise unsupported("Use y' + a y = p(x), with constant a and a polynomial p.")
    # Parse the entire remaining left side, so an independent term cannot
    # accidentally become part of the multiplier of y.
    linear = Expression("y")
    term = linear.parse(match[1] or "0")
    y = SYMBOLS["y"]
    coefficient = term.coeff(y)
    if linear.conditions or term != coefficient * y:
        raise unsupported("After y', use only a constant multiple of y.")
    if not coefficient.is_Rational or abs(coefficient) > 100:
        raise unsupported("Use a constant rational coefficient between -100 and 100.")
    expr = Expression("x")
    rhs = expr.parse(match[2])
    if expr.conditions or not rhs.is_polynomial(X) or sp.degree(rhs, X) > 3:
        raise unsupported("Use a polynomial right side through degree 3, defined for all real x.")
    initial = bool(request.initial_x or request.initial_y)
    if initial:
        x0, y0 = _number(request.initial_x), _number(request.initial_y)
    if request.at and not initial:
        raise TurnFailure(FailureKind.MISSING, "What initial condition fixes C?")

    def resolve(candidate: sp.Expr) -> sp.Expr:
        if initial and C in candidate.free_symbols:
            constraint = candidate.subs(X, x0) - y0
            if not constraint.is_polynomial(C) or sp.degree(constraint, C) != 1:
                raise unsupported("The initial condition must fix one linear parameter C.")
            constant = -constraint.subs(C, 0) / constraint.diff(C)
            candidate = candidate.subs(C, constant)
        return candidate

    def check(candidate: sp.Expr) -> tuple[sp.Expr, sp.Expr]:
        residual = finite(sp.simplify(candidate.diff(X) + coefficient * candidate - rhs))
        ic = finite(sp.simplify(candidate.subs(X, x0) - y0)) if initial else sp.Integer(0)
        return residual, ic

    # Match polynomial coefficients in descending order for the particular solution.
    if coefficient:
        particular = sp.Integer(0)
        for degree in range(3, -1, -1):
            remainder = sp.expand(rhs - particular.diff(X) - coefficient * particular)
            particular += remainder.coeff(X, degree) * X ** degree / coefficient
    else:
        particular = sp.integrate(rhs, X)
    general = resolve(C * sp.exp(-coefficient * X) + particular)
    if request.candidate:
        candidate = Expression("xc")
        proposed = resolve(candidate.parse(request.candidate))
        if candidate.conditions or proposed.has(sp.Abs, sp.sign):
            raise unsupported("Use a differentiable candidate defined for every real x.")
        residual, ic = check(proposed)
        if residual != 0 or ic != 0:
            detail = f"For {text}, y = {show(proposed)} fails substitution."
            explanation = f"Residual y' + ({show(coefficient)})y − ({show(rhs)}) = {show(residual)}."
            if initial:
                explanation += f" Initial-condition residual = {show(ic)}."
            correction = ""
            corrected = correct and check(general) == (0, 0)
            if corrected:
                delta = sp.simplify(general - proposed)
                change = ""
                if not delta.free_symbols and coefficient and residual != 0:
                    explanation += (
                        f" A constant shift k leaves y' unchanged and changes the residual "
                        f"by ({show(coefficient)})k."
                    )
                if not delta.free_symbols and delta.is_negative:
                    change = f"Subtract {show(-delta)}. "
                elif not delta.free_symbols and delta.is_positive:
                    change = f"Add {show(delta)}. "
                correction = f"{change}Corrected y = {show(general)}. Verified residual = 0."
                if initial:
                    correction += " Initial condition also verified."
                else:
                    correction += " C is arbitrary."
            return MathResult(show(residual), detail, Verification.CONTRADICTED,
                              explanation, correction=correction, correction_verified=corrected)
        general = proposed
    if check(general) != (0, 0):
        raise unsupported("The solution could not be confirmed by substitution.")
    detail = f"{text} → y = {show(general)}."
    if C in general.free_symbols:
        detail += " C is an arbitrary real constant."
    explanation = "Substitution gives residual = 0."
    if initial:
        explanation += f" Verified y({show(x0)}) = {show(y0)}."
    if request.at:
        value = finite(sp.simplify(general.subs(X, _number(request.at))))
        return MathResult(show(value), f"{detail} y({request.at}) = {show(value)}.",
                          Verification.VERIFIED, explanation, decimal(value))
    return MathResult(show(general), detail, Verification.VERIFIED, explanation)


def evaluate(payload: dict) -> dict:
    correct = payload.pop("allow_correction") is True
    request = MathRequest(**payload)
    kind = MathKind(request.kind)
    if kind == MathKind.NUMERIC:
        result = _numeric(request.expression, request.unit)
    elif kind == MathKind.MATRIX:
        from lynx_core.matrix_math import matrix_result

        result = matrix_result(request.expression)
    elif kind == MathKind.SOLVE:
        result = _equation(request)
    elif kind == MathKind.ODE:
        result = _ode(request, correct)
    else:
        result = _symbolic(request)
    if len(result.answer()) > MAX_OUTPUT:
        raise limit("The result exceeds 2,048 characters.")
    return asdict(result)
