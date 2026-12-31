"""The default subject: pass-through prompt lens, today's behavior.

The genre lens still lives in analyze.compose_system, so General adds nothing to the base
system prompt and keeps every existing stage byte-identical.
"""
from __future__ import annotations


class GeneralSubject:
    name = "general"

    def system_prompt(self, base: str) -> str:
        return base


General = GeneralSubject()
