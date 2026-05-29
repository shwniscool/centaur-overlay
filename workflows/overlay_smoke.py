"""Overlay smoke-test workflow.

Confirms the overlay's `workflows/` directory is on `WORKFLOW_DIRS` and that the
engine can discover and run an overlay-provided workflow. Trigger with:

    call workflow run '{"workflow_name":"overlay_smoke"}'

Replace with real organization workflows.
"""

from __future__ import annotations

import datetime as dt
import os
import socket
from typing import Any

from api.workflow_engine import WorkflowContext

WORKFLOW_NAME = "overlay_smoke"


async def handler(params: Any, ctx: WorkflowContext) -> dict[str, Any]:
    return {
        "overlay": True,
        "echoed": params,
        "executed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "hostname": socket.gethostname(),
        "centaur_workflow_run_id": os.environ.get("CENTAUR_WORKFLOW_RUN_ID"),
    }
