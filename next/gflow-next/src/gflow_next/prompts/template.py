"""Minimal renderer for the R4 template syntax.

    {{!-- comment --}}          dropped (may span lines)
    {{slot}} / {{a.b}}          value lookup through the scope stack
    {{#name}} ... {{/name}}     list -> repeat per item; dict -> push scope; truthy -> once; falsy -> drop
    [[if cond]] ... [[/if]]     cond: `name`, `name=value`, `name>=x`, `name<x`, `name<=n`, `name>n`
                                shot_size comparisons use SHOT_SIZE_ORDER (tight -> wide)

After rendering every line is whitespace-collapsed and empty lines are dropped.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ..contracts.shot import SHOT_SIZE_ORDER

_COMMENT = re.compile(r"\{\{!--.*?--\}\}", re.DOTALL)
_SECTION = re.compile(r"\{\{#([\w.]+)\}\}(.*?)\{\{/\1\}\}", re.DOTALL)
_IF = re.compile(r"\[\[if ([^\]]+)\]\](.*?)\[\[/if\]\]", re.DOTALL)
_VAR = re.compile(r"\{\{([\w.]+)\}\}")
_COND = re.compile(r"^\s*([\w.]+)\s*(>=|<=|=|>|<)?\s*([\w.-]*)\s*$")


class TemplateError(ValueError):
    pass


def _lookup(scopes: list[Any], name: str) -> Any:
    for scope in reversed(scopes):
        value: Any = scope
        ok = True
        for part in name.split("."):
            if isinstance(value, Mapping) and part in value:
                value = value[part]
            elif hasattr(value, part) and not isinstance(value, (str, int, float)):
                value = getattr(value, part)
            else:
                ok = False
                break
        if ok:
            return value
    return None


def _truthy(value: Any) -> bool:
    return bool(value) and value != 0


def _compare(left: Any, op: str, right: str, name: str) -> bool:
    if name.endswith("shot_size") and right in SHOT_SIZE_ORDER and left in SHOT_SIZE_ORDER:
        lv, rv = SHOT_SIZE_ORDER.index(left), SHOT_SIZE_ORDER.index(right)
    else:
        try:
            lv, rv = float(left), float(right)
        except (TypeError, ValueError):
            lv, rv = str(left), right
    return {
        "=": lv == rv, ">=": lv >= rv, "<=": lv <= rv, ">": lv > rv, "<": lv < rv,  # type: ignore[operator]
    }[op]


def _eval(cond: str, scopes: list[Any]) -> bool:
    m = _COND.match(cond)
    if not m:
        raise TemplateError(f"bad condition {cond!r}")
    name, op, right = m.groups()
    left = _lookup(scopes, name)
    if not op:
        return _truthy(left)
    if left is None:
        return False
    return _compare(left, op, right, name)


def _render(text: str, scopes: list[Any]) -> str:
    def section(m: re.Match[str]) -> str:
        value = _lookup(scopes, m.group(1))
        body = m.group(2)
        if isinstance(value, list):
            return "".join(_render(body, [*scopes, item]) for item in value)
        if isinstance(value, Mapping):
            return _render(body, [*scopes, value]) if value else ""
        return _render(body, scopes) if _truthy(value) else ""

    def cond(m: re.Match[str]) -> str:
        return _render(m.group(2), scopes) if _eval(m.group(1), scopes) else ""

    # Sections first (they may contain [[if]] that depends on the item scope), then ifs, then vars.
    prev = None
    while prev != text:
        prev = text
        text = _SECTION.sub(section, text, count=1)
    prev = None
    while prev != text:
        prev = text
        text = _IF.sub(cond, text, count=1)

    def var(m: re.Match[str]) -> str:
        value = _lookup(scopes, m.group(1))
        return "" if value is None else str(value)

    return _VAR.sub(var, text)


def render(template: str, context: Mapping[str, Any]) -> str:
    text = _COMMENT.sub("", template)
    out = _render(text, [context])
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in out.splitlines()]
    return "\n".join(ln for ln in lines if ln)


_FIXES = [
    (re.compile(r"[ \t]+([,.;:])"), r"\1"),  # "word ," -> "word,"
    (re.compile(r"([,;])(?:[ \t]*[,;])+"), r"\1"),  # ", ," -> ","
    (re.compile(r",[ \t]*\."), "."),  # ", ." -> "."
    (re.compile(r"\.(?:[ \t]*\.)+"), "."),  # ".." -> "."
    (re.compile(r":[ \t]*\."), "."),  # "Sound: ." -> "."
    (re.compile(r"[ \t]{2,}"), " "),
    (re.compile(r"—[ \t]*\."), "."),
]


def normalise(text: str) -> str:
    """Remove artefacts of empty slots: doubled punctuation, stray spaces, empty clauses, label-only lines."""
    text = "\n".join(ln for ln in text.splitlines() if not re.fullmatch(r"\s*[A-Za-z ]+:\s*\.?\s*", ln))
    for _ in range(3):
        for pattern, repl in _FIXES:
            text = pattern.sub(repl, text)
    lines = [ln.strip(" ,;") for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln and ln not in {".", ":"})
