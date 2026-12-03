"""remember: upsert into the coach memory."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field
from sqlalchemy.orm import Session

from app.db.models import CoachMemory
from app.tools.registry import Tool, ToolInput, register


class RememberInput(ToolInput):
    key: str = Field(pattern=r"^[a-z0-9_]{1,64}$", description="z. B. goal, injury, preference")
    value: str = Field(min_length=1, max_length=2000)


def remember(session: Session, args: RememberInput, now: datetime) -> dict[str, Any]:
    row = session.get(CoachMemory, args.key)
    if row is None:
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
