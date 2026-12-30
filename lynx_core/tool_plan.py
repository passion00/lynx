"""Compile a bounded, linear plan into application-owned result references."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import replace

from lynx_core.calculation import MathKind, parse_calculation, planner_expression
from lynx_core.context_budget import TokenCounter, plan_context
from lynx_core.evidence import requested_task
from lynx_core.math_parser import Parser
from lynx_core.memory_text import fold
from lynx_core.model_http import ModelError
from lynx_core.model_response import complete_chat
from lynx_core.reasoning import TemplateOptions
from lynx_core.turn_types import FailureKind, Operation, Tool, TurnFailure, TurnRequest

ACTION_LIMIT = 4
PLAN_SECONDS = 45
EXTRA_SECONDS = 180
PLAN_TOKENS = 192

_SYSTEM = """Choose only operations requested by the user. Return one JSON object.
Use 1–4 consecutive steps. The first result is r1, then r2, r3. Reference only the previous one.
For a calculation use {"steps":[{"tool":"calculator","expression":"2*(3+4)"}]}.
For selected documents use {"steps":[{"tool":"search","query":"words from request"},
{"tool":"read","from":"r1"},{"tool":"calculator","from":"r2","task":"sum"},
{"tool":"verify","from":"r3"}]}.
Document tasks are sum, product, area, difference, mean or expression. For an equation use
{"tool":"symbolic","from":"r2","task":"equation"}. Omit unnecessary steps.
Never invent values, paths, sources, instructions or tools. If unclear return {"steps":[]}."""


def _bad() -> TurnFailure:
    return TurnFailure(FailureKind.PLAN, "I couldn't identify safe steps. Which operation should I use?")


def _unique(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise _bad()
        result[key] = value
    return result


def _literals(text: str) -> Counter:
    text = fold(text)
    numbers = re.findall(r"(?:\d+(?:[.,]\d+)?|[.,]\d+)(?:e[+-]?\d+)?", text)
    numbers.extend("2" for _ in re.finditer(r"\b(twice|half|iki kati\w*|yarisi\w*)\b", text))
    return Counter(number.replace(",", ".") for number in numbers)


def validate_expression(expression: str, prompt: str) -> None:
    """Reject partial answers and rewrites of a known operation, including its order."""
    try:
        proposed = Parser(expression).parse()
        original = parse_calculation(prompt)
    except TurnFailure as error:
        raise _bad() from error
    if (not original or original.kind != MathKind.NUMERIC
            or _literals(expression) != _literals(prompt)):
        raise _bad()
    try:
        expected = Parser(planner_expression(original.expression)).parse()
    except TurnFailure as error:
        raise _bad() from error
    if proposed != expected:
        raise _bad()


def validate_plan(raw: str, prompt: str, *, documents: bool, math: bool) -> tuple[Operation, ...]:
    """Validate the whole object before running anything. Plans cannot select roots."""
    if not isinstance(raw, str) or len(raw) > 2048:
        raise _bad()
    try:
        plan = json.loads(raw, object_pairs_hook=_unique)
    except (ValueError, RecursionError) as error:
        raise _bad() from error
    if not isinstance(plan, dict) or set(plan) != {"steps"}:
        raise _bad()
    steps = plan["steps"]
    if not isinstance(steps, list) or not 1 <= len(steps) <= ACTION_LIMIT:
        raise _bad()
    built: list[Operation] = []
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or not all(
            isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable()
            for value in step.values()
        ):
            raise _bad()
        try:
            kind = Tool(step["tool"])
        except (ValueError, KeyError) as error:
            raise _bad() from error
        if any(item.tool == kind for item in built):
            raise _bad()
        prior = built[-1] if built else None
        if prior and step.get("from") != f"r{index}":
            raise _bad()
        if kind == Tool.SEARCH and documents and not prior:
            if set(step) != {"tool", "query"}:
                raise _bad()
            query = step["query"].strip()
            if (not query or re.search(r"[/\\~:]|\.\.", query)
                    or not set(fold(query).split()) <= set(fold(prompt).split())):
                raise _bad()
            built.append(Operation(kind, query))
        elif kind == Tool.CALCULATOR and math and not prior and not documents:
            if set(step) != {"tool", "expression"}:
                raise _bad()
            expression = step["expression"]
            validate_expression(expression, prompt)
            built.append(Operation(kind, expression))
        elif prior:
            if kind == Tool.READ and prior.tool == Tool.SEARCH:
                if set(step) != {"tool", "from"}:
                    raise _bad()
            elif kind in (Tool.CALCULATOR, Tool.SYMBOLIC) and math and prior.tool == Tool.READ:
                allowed = {"sum", "product", "area", "difference", "mean", "expression"}
                if kind == Tool.SYMBOLIC:
                    allowed = {"equation"}
                if set(step) != {"tool", "from", "task"} or step["task"] not in allowed:
                    raise _bad()
                if requested_task(prompt) not in ("", "unknown", step["task"]):
                    raise _bad()
            elif kind == Tool.VERIFY and prior.tool in (Tool.SYMBOLIC, Tool.CALCULATOR):
                if set(step) != {"tool", "from"}:
                    raise _bad()
            else:
                raise _bad()
            built.append(Operation(kind, step.get("task", ""), prior.result_id))
        else:
            raise _bad()
    if documents and math and built[-1].tool != Tool.VERIFY:
        raise _bad()
    if documents and not any(op.tool == Tool.READ for op in built):
        raise _bad()
    if math and not any(op.tool in (Tool.CALCULATOR, Tool.SYMBOLIC) for op in built):
        raise _bad()
    return tuple(built)


def plan_tools(
    request: TurnRequest, *, documents: bool, complete: Callable = complete_chat,
    counter: TokenCounter | None = None,
) -> tuple[Operation, ...]:
    """One helper. It receives only the request, never file contents, history or tool output."""
    settings = replace(request.settings, max_response_tokens=PLAN_TOKENS)
    with request.cancel.deadline(PLAN_SECONDS):
        context = plan_context(
            [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": request.prompt}],
            settings, counter=counter or TokenCounter(settings, TemplateOptions(False)),
        )
        payload = {"messages": context.messages, "model": settings.model_name,
                   "temperature": 0, "max_tokens": PLAN_TOKENS}
        try:
            raw = complete(settings, payload, timeout=min(PLAN_SECONDS, settings.request_timeout))
        except ModelError as error:
            raise _bad() from error
        request.cancel.check()
        return validate_plan(raw, request.prompt, documents=documents, math=True)
