"""Shared base classes, error envelope and version dispatch for v1 contracts."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = 1

Sha256 = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
NonEmpty = Annotated[str, Field(min_length=1)]


class Contract(BaseModel):
    """Base for every persisted record. Unknown fields are rejected so typos surface early."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Cost(Contract):
    unit: Literal["flow_credits", "usd_micros", "none"] = "flow_credits"
    amount: int = Field(0, ge=0)


class ContractError(ValueError):
    """Raised when a record cannot be parsed into a known contract."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details or {}

    def envelope(self) -> ErrorEnvelope:
        return ErrorEnvelope(code=self.code, message=self.message, details=self.details)


class ErrorEnvelope(Contract):
    """Uniform error shape for CLI --json output and future MCP responses."""

    kind: Literal["error"] = "error"
    schema_version: Literal[1] = 1
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
