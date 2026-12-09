"""CompiledPrompt and lint report contracts."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .common import Contract, Sha256

Severity = Literal["error", "warn"]


class LintFinding(Contract):
    rule_id: str
    severity: Severity
    penalty: int
    message: str


class LintReport(Contract):
    kind: Literal["lint_report"] = "lint_report"
    schema_version: Literal[1] = 1
    rules_version: str
    target: str
    score: int = Field(ge=0, le=100)
    band: str
    blocked: bool
    findings: list[LintFinding] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)  # rules that needed context we did not have

    def errors(self) -> list[LintFinding]:
        return [f for f in self.findings if f.severity == "error"]


class RefUse(Contract):
    """One reference in the exact order it must be attached (Image N)."""

    n: int = Field(ge=1)
    source: str  # character:ben | set:birthday_yard/A_WIDE | prop:red_pail | keyframe:s20 | path
    role: str
    label: str
    use_only_for: str | None = None
    path: str | None = None  # None when the file is produced upstream (e.g. the shot's keyframe)
    sha256: Sha256 | None = None


class CompiledPrompt(Contract):
    kind: Literal["compiled_prompt"] = "compiled_prompt"
    schema_version: Literal[1] = 1
    shot_id: str | None
    target: str
    template_id: str
    model_id: str
    text: str
    refs: list[RefUse] = Field(default_factory=list)
    duration_s: int | None = None
    compiler_version: str
    template_digest: Sha256
    input_digest: Sha256
    card_digests: dict[str, Sha256] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    lint: LintReport | None = None
