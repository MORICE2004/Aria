"""Natural User Control Commands Parser & Dispatcher.

Parses natural instructions from Morice (e.g. via chat, UI, or API):
- "ARIA, don't do that anymore."
- "ARIA, that's exactly how I talk."
- "ARIA, more casual."
- "ARIA, less English."
- "ARIA, use emojis less."
- "ARIA, don't ask questions."
- "ARIA, remember how I answered him."
- "ARIA, forget this."
- "ARIA, stop responding to her."

Maps them to the appropriate scope (global, relationship, contact, topic, situation)
and applies structural updates immediately.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.communication.negative_preferences import record_negative_preference
from src.communication.habit_model import record_habit_observation, ConversationalHabit
from src.models import Contact

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CommandExecutionResult:
    recognized: bool
    command_type: str
    action_taken: str
    target_scope: str
    applied_rule: str
    detail: str


async def parse_and_execute_user_command(
    session: AsyncSession,
    text: str,
    contact_id: str | None = None,
) -> CommandExecutionResult:
    """Parse a natural voice or text command from Morice and apply scoped updates."""
    clean = text.strip()
    lower = clean.lower()

    # Strip conversational prefix if present ("ARIA, ...", "aria: ...", "hey aria ...")
    clean_prompt = re.sub(r"^(hey\s+)?aria[\s,:!-]+", "", lower).strip()

    contact = None
    if contact_id:
        contact = await session.get(Contact, contact_id)
    relationship = getattr(contact, "relationship", "unknown") or "unknown"
    scope_type = "contact" if contact_id else ("relationship" if relationship != "unknown" else "global")
    scope_value = contact_id if contact_id else (relationship if relationship != "unknown" else "")

    # 1. Stop responding / Pause autonomy
    if any(p in clean_prompt for p in ("stop responding to her", "stop responding to him", "stop responding", "pause autonomy", "turn off autonomy")):
        if contact:
            contact.autonomy_enabled = False
            contact.paused = True
            await session.commit()
            return CommandExecutionResult(
                recognized=True,
                command_type="pause_autonomy",
                action_taken="Disabled autonomous replies for contact",
                target_scope=f"contact:{contact.name}",
                applied_rule="Autonomy disabled; drafts only",
                detail=f"Autonomy paused for {contact.name}.",
            )

    # 2. More casual / Too formal
    if any(p in clean_prompt for p in ("more casual", "too formal", "less formal", "be casual", "not formal")):
        pref = await record_negative_preference(
            session,
            directive="Do not use formal or stiff phrasing",
            category="tone",
            scope_type=scope_type,
            scope_value=scope_value,
            contact_id=contact_id,
            weight=1.5,
            source="user_command",
        )
        return CommandExecutionResult(
            recognized=True,
            command_type="adjust_tone",
            action_taken="Recorded casual tone constraint",
            target_scope=f"{scope_type}:{scope_value or 'all'}",
            applied_rule=pref.directive,
            detail="Configured preference for casual conversational register.",
        )

    # 3. Less English / More Swahili / Code-switch
    if any(p in clean_prompt for p in ("less english", "more swahili", "more sheng", "ongea kiswahili", "tumia kiswahili")):
        if contact:
            contact.language_preference = "kiswahili"
            await session.commit()
        await record_habit_observation(
            session,
            habit_type=ConversationalHabit.SWITCH_LANGUAGE,
            scope_type=scope_type,
            scope_value=scope_value,
            increment=2,
        )
        return CommandExecutionResult(
            recognized=True,
            command_type="adjust_language",
            action_taken="Elevated Swahili/Sheng code-switching preference",
            target_scope=f"{scope_type}:{scope_value or 'all'}",
            applied_rule="Prefer Kiswahili / Sheng code-switching over English",
            detail="Switched language profile to favor East African code-switching.",
        )

    # 4. Don't ask questions
    if any(p in clean_prompt for p in ("don't ask questions", "dont ask questions", "stop asking questions", "no questions", "don't ask here")):
        pref = await record_negative_preference(
            session,
            directive="Do not ask follow-up questions in response",
            category="question",
            scope_type=scope_type,
            scope_value=scope_value,
            contact_id=contact_id,
            weight=1.8,
            source="user_command",
        )
        return CommandExecutionResult(
            recognized=True,
            command_type="suppress_questions",
            action_taken="Enforced zero unprompted question constraint",
            target_scope=f"{scope_type}:{scope_value or 'all'}",
            applied_rule=pref.directive,
            detail="Questions will be stripped from candidate responses.",
        )

    # 5. Use emojis less / no emojis
    if any(p in clean_prompt for p in ("use emojis less", "less emojis", "no emojis", "stop using emojis", "don't use this emoji", "dont use emojis")):
        pref = await record_negative_preference(
            session,
            directive="Do not use emojis or excessive emoji reactions",
            category="emoji",
            scope_type=scope_type,
            scope_value=scope_value,
            contact_id=contact_id,
            weight=1.5,
            source="user_command",
        )
        return CommandExecutionResult(
            recognized=True,
            command_type="suppress_emojis",
            action_taken="Suppressed emoji frequency",
            target_scope=f"{scope_type}:{scope_value or 'all'}",
            applied_rule=pref.directive,
            detail="Emoji probability reduced and emoji usage restricted.",
        )

    # 6. Don't do that anymore / Don't say that
    if any(p in clean_prompt for p in ("don't do that anymore", "dont do that", "don't say that", "dont say that", "not how i talk")):
        pref = await record_negative_preference(
            session,
            directive=f"Do not repeat the recent phrasing or action: '{clean}'",
            category="phrasing",
            scope_type=scope_type,
            scope_value=scope_value,
            contact_id=contact_id,
            weight=2.0,
            source="user_command",
        )
        return CommandExecutionResult(
            recognized=True,
            command_type="negative_behavior",
            action_taken="Recorded strict negative constraint",
            target_scope=f"{scope_type}:{scope_value or 'all'}",
            applied_rule=pref.directive,
            detail="Action flagged as uncharacteristic and constrained.",
        )

    # 7. Positive reinforcement: That's exactly how I talk
    if any(p in clean_prompt for p in ("that's exactly how i talk", "thats how i talk", "perfect style", "good job aria", "spot on")):
        await record_habit_observation(
            session,
            habit_type=ConversationalHabit.CONTINUE_TOPIC,
            scope_type=scope_type,
            scope_value=scope_value,
            increment=2,
        )
        return CommandExecutionResult(
            recognized=True,
            command_type="positive_reinforcement",
            action_taken="Reinforced active stylistic profile",
            target_scope=f"{scope_type}:{scope_value or 'all'}",
            applied_rule="Confirmed authentic phrasing",
            detail="Increased confidence weighting on current behavioral vector.",
        )

    # Fallback generic command
    return CommandExecutionResult(
        recognized=False,
        command_type="unrecognized",
        action_taken="None",
        target_scope="none",
        applied_rule="None",
        detail=f"Command '{clean}' was not recognized as a structured behavioral directive.",
    )
