"""Cheap bilingual turn policy and conservative local template negotiation."""

from __future__ import annotations

import http.client
import re
from dataclasses import dataclass

from lynx_core.calculation import date_question
from lynx_core.memory_text import fold
from lynx_core.model_http import ModelError, request_json
from lynx_core.settings import LynxSettings
from lynx_core.turn_types import Mode, ModeDecision

_COMPLEX = re.compile(
    r"\b(check|verify|disprove|prove|proof|counterexample|compare|contrast|derive|"
    r"assumptions?|step by step|then|explain the error|differentiate|integrat\w*|"
    r"solve|equation|versus|kontrol|dogrula\w*|kanit\w*|ispat\w*|karsilastir\w*|"
    r"adim adim|once .+ sonra|denkle\w*|coz|turev\w*|integral\w*)\b"
    r"|\by['′’]\s*[-+=−]"
)
_CALCULATION = re.compile(
    r"\d\s*[-+*/÷×^%−]|\b(?:compute|calculat\w*|convert|hesap\w*|kac(?:tir|dir)?|"
    r"yuzde|carpimi|determinant\w*|medyan\w*)\b|\d.*\bcevir\b"
)

DEEP_INSTRUCTION = (
    "Break the problem into parts privately. Identify assumptions and test at least one "
    "way the conclusion could be false. Give the conclusion, relevant assumptions, a "
    "concise check and any uncertainty. Respect requests for a specific answer format. "
    "Do not disclose private reasoning or claim a tool ran."
)


def decide_mode(prompt: str, mode: str | Mode) -> ModeDecision:
    selected = Mode(mode)
    if selected == Mode.INSTANT:
        return ModeDecision(selected, Mode.INSTANT, "Instant · one short answer.")
    if selected == Mode.DEEP:
        return ModeDecision(selected, Mode.DEEP, "Deep · check assumptions and alternatives.", 512)
    text = fold(prompt[:4096])
    calculation = bool(_CALCULATION.search(text)) and not date_question(text)
    if _COMPLEX.search(text) or text.count("?") > 1 or (
        calculation and (len(_CALCULATION.findall(text)) > 2 or re.search(r"\b(and|ve)\b", text))
    ):
        reason = "a multi-step calculation" if calculation else "a check or multi-part question"
        return ModeDecision(selected, Mode.DEEP, f"Auto chose Deep for {reason}.", 256)
    if calculation:
        return ModeDecision(selected, Mode.AUTO, "Auto detected a possible calculation.")
    return ModeDecision(selected, Mode.INSTANT, "Auto chose a direct answer.")


@dataclass(frozen=True)
class TemplateOptions:
    enabled: bool | None = None
    budget_key: str = ""
    allowance: int = 0

    def parameters(self) -> dict:
        if self.enabled is None:
            return {}
        result = {"chat_template_kwargs": {"enable_thinking": self.enabled}}
        if self.budget_key and self.allowance:
            result[self.budget_key] = self.allowance
        return result

    @property
    def description(self) -> str:
        if self.enabled is None:
            return "Template control unconfirmed. Using server defaults and turn limits."
        if not self.enabled:
            return "Requested thinking off."
        if self.allowance:
            return f"Requested a separate {self.allowance}-token thinking budget."
        return "Requested thinking. No separate budget confirmed. Turn limits apply."


def template_options(settings: LynxSettings, decision: ModeDecision) -> TemplateOptions:
    """Probe with constant data, never a chat. Neither probe generates tokens."""
    unsupported = (OSError, http.client.HTTPException, ModelError, ValueError, TypeError, KeyError)
    try:
        def render(enabled: bool) -> str:
            data = request_json(
                settings,
                "/apply-template",
                {
                    "messages": [{"role": "user", "content": "Hello"}],
                    "chat_template_kwargs": {"enable_thinking": enabled},
                },
                timeout=2,
            )
            value = data["prompt"]
            if not isinstance(value, str) or not value:
                raise ValueError
            return value

        off, on = render(False), render(True)
        # A successful HTTP response alone is insufficient. Qwen templates
        # commonly close an empty reasoning block when thinking is disabled.
        off_tags = re.findall(r"</?think>", off, re.I)
        on_tags = re.findall(r"</?think>", on, re.I)
        if (off_tags == on_tags or not (
                re.search(r"<think>\s*</think>\s*$", off, re.I)
                or re.search(r"<think>\s*$", on, re.I)
        )):
            return TemplateOptions()
    except unsupported:
        return TemplateOptions()
    if not decision.thinking_allowance:
        return TemplateOptions(False)
    try:
        props = request_json(settings, "/props", timeout=2)
        defaults = props["default_generation_settings"]
        params = defaults.get("params", defaults) if isinstance(defaults, dict) else {}
        if isinstance(params, dict):
            for key in ("reasoning_budget", "reasoning_budget_tokens"):
                if type(params.get(key)) is int:
                    return TemplateOptions(True, key, decision.thinking_allowance)
    except unsupported:
        pass
    return TemplateOptions(True)
