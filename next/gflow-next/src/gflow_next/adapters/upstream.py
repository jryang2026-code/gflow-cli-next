"""Upstream gflow adapter (P1). NOT IMPLEMENTED.

Decision (P0): gflow-next does not import `gflow_cli`. The adapter will call the
`gflow` CLI in a subprocess with `--json` and parse its envelope, so this package
stays free of playwright/mcp and of upstream internals. A version-pinned service
adapter (importing gflow_cli) is only worth adding where one FlowApiClient must
be reused across calls; that would be a separate, explicit change.
"""

from __future__ import annotations

GFLOW_BIN = "gflow"  # resolved on PATH; override with GFLOW_NEXT_GFLOW_BIN in the implementation
