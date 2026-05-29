"""Example overlay tool CLI.

Demonstrates the shape of an overlay-provided tool. The Centaur API discovers it
because `/app/overlay/org/tools` is appended to `TOOL_DIRS`. Replace the body
with a real client; keep the Typer-app + `[tool.centaur]` manifest convention so
discovery and secret injection work the same as base-repo tools.
"""

from __future__ import annotations

import os

import typer
from rich.console import Console

app = typer.Typer(name="example_warehouse", help="Example overlay warehouse tool for AI agents")
console = Console()

BASE_URL = os.environ.get("WAREHOUSE_BASE_URL", "https://warehouse.example.internal")


@app.command()
def query(sql: str = typer.Argument(..., help="Read-only SQL to run against the warehouse")) -> None:
    """Run a read-only query (stub — wire up a real warehouse client here)."""
    console.print(
        {
            "status": "stub",
            "base_url": BASE_URL,
            "sql": sql,
            "note": "Replace this stub with a real warehouse client.",
        }
    )


if __name__ == "__main__":
    app()
