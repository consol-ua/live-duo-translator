"""Async tool declaration builder and non-blocking function-call executor."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional

from google.genai import types

from .glossary import DomainGlossary


@dataclass
class ActionItem:
    """Captured meeting or session action item."""

    timestamp: str
    text: str
    owner: Optional[str] = None


class AsyncToolRunner:
    """Builds Gemini tool declarations and executes function calls asynchronously."""

    MAX_ACTION_ITEMS: int = 50

    def __init__(self, glossary: Optional[DomainGlossary] = None) -> None:
        """Initialize runner with a domain glossary and empty action item list."""
        self.glossary: DomainGlossary = (
            glossary if glossary is not None else DomainGlossary()
        )
        self.action_items: list[ActionItem] = []

    def build_tools(self) -> list[types.Tool]:
        """Return Gemini Tool declarations for glossary lookup and action item capture."""
        lookup_decl = types.FunctionDeclaration(
            name="lookup_domain_glossary",
            description=(
                "Look up the definition of an engineering or domain-specific term "
                "from the session glossary."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "term": types.Schema(
                        type=types.Type.STRING,
                        description="The technical or domain term to look up.",
                    ),
                },
                required=["term"],
            ),
        )

        capture_decl = types.FunctionDeclaration(
            name="capture_action_item",
            description=(
                "Record a concrete follow-up action item mentioned during the conversation."
            ),
            parameters=types.Schema(
                type=types.Type.OBJECT,
                properties={
                    "text": types.Schema(
                        type=types.Type.STRING,
                        description="Concise description of the action item.",
                    ),
                    "owner": types.Schema(
                        type=types.Type.STRING,
                        description="Optional person or team responsible for the action item.",
                        nullable=True,
                    ),
                },
                required=["text"],
            ),
        )

        return [types.Tool(function_declarations=[lookup_decl, capture_decl])]

    async def execute_call(self, function_call: Any) -> types.FunctionResponse:
        """Execute a Gemini FunctionCall asynchronously and return a FunctionResponse."""
        call_id: Optional[str] = getattr(function_call, "id", None)
        name: str = str(getattr(function_call, "name", "") or "")
        raw_args = getattr(function_call, "args", None)
        args: dict[str, Any] = dict(raw_args) if raw_args is not None else {}

        if name == "lookup_domain_glossary":
            term = str(args.get("term", "")).strip()
            definition = await asyncio.to_thread(self.glossary.lookup, term)
            response: dict[str, Any] = {
                "found": definition is not None,
                "term": term,
                "definition": definition,
            }
        elif name == "capture_action_item":
            text = str(args.get("text", "")).strip()
            raw_owner = args.get("owner")
            owner = (
                str(raw_owner).strip()
                if raw_owner is not None and str(raw_owner).strip()
                else None
            )
            if text:
                item = ActionItem(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    text=text,
                    owner=owner,
                )
                self.action_items.append(item)
                if len(self.action_items) > self.MAX_ACTION_ITEMS:
                    self.action_items = self.action_items[-self.MAX_ACTION_ITEMS :]
            response = {
                "captured": bool(text),
                "text": text,
                "owner": owner,
                "total_action_items": len(self.action_items),
            }
        else:
            response = {"error": f"Unknown tool: {name}"}

        return types.FunctionResponse(id=call_id, name=name, response=response)

    def snapshot_action_items(self) -> list[dict[str, Optional[str]]]:
        """Return serialized copies of all captured action items."""
        return [asdict(item) for item in self.action_items]

    def reset(self) -> None:
        """Clear all captured action items."""
        self.action_items.clear()
