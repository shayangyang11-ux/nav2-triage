"""Shared CLI option contracts for top-level commands."""

from pathlib import Path
from typing import Annotated

import typer

JsonOption = Annotated[bool, typer.Option("--json", help="Emit a v1 JSON document.")]
Database = Annotated[Path, typer.Option("--db", help="Local SQLite run database.")]
