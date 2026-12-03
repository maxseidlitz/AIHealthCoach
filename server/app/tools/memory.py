"""remember: upsert into the coach memory.

At most ``MAX_KEYS`` distinct keys; new keys beyond that are rejected, updates still work.
SECURITY NOTE (for the M4 prompts): memory values are written by the model/MCP client and are
UNTRUSTED DATA, including ``goal`` (which ``get_overview`` returns). Whenever they are placed
into a prompt they must be delimited and labelled as data, never as instructions.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import CoachMemory
from app.tools.registry import Tool, ToolError, ToolInput, register

MAX_KEYS = 100


class RememberInput(ToolInput):
    key: str = Field(pattern=r"^[a-z0-9_]{1,64}$", description="z. B. goal, injury, preference")
    value: str = Field(min_length=1, max_length=2000)


def remember(session: Session, args: RememberInput, now: datetime) -> dict[str, Any]:
    row = session.get(CoachMemory, args.key)
    if row is None:
        total = session.scalar(select(func.count()).select_from(CoachMemory)) or 0
        if total >= MAX_KEYS:
            raise ToolError(
                f"Coach-Gedächtnis voll (höchstens {MAX_KEYS} Einträge); "
                "vorhandene Schlüssel können überschrieben werden."
            )
        session.add(CoachMemory(key=args.key, value=args.value))
    else:
        row.value = args.value
    session.flush()
    return {"key": args.key, "stored": True}


register(
    Tool(
        name="remember",
        description=(
            "Schreibt einen Eintrag ins Coach-Gedächtnis (Ziele, Vorlieben, Verletzungen); "
            "überschreibt vorhandenen Eintrag mit demselben Schlüssel."
        ),
        input_model=RememberInput,
        handler=remember,
        writes=True,
    )
)
