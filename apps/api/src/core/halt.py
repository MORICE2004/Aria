"""The one question every action pathway asks before acting: may ARIA act at all?

The emergency stop lives in the database (`AutonomyState`), so it survives a
restart. This is the only reader that action code should use, so no pathway can
have its own idea of what "stopped" means.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession


class ExecutionHalted(Exception):
    """ARIA is stopped. Nothing may act until MORICE clears it."""


async def is_halted(session: AsyncSession) -> bool:
    from src.models import AutonomyState

    # refresh: a long-lived session must not answer from its own cache.
    state = await session.get(AutonomyState, "singleton", populate_existing=True)
    return bool(state and state.emergency_stop)


async def may_act_alone(session: AsyncSession) -> bool:
    """For work nobody asked for just now. "Pause" ends that too, not only the stop."""
    from src.models import AutonomyState

    state = await session.get(AutonomyState, "singleton", populate_existing=True)
    return not (state and (state.emergency_stop or state.paused))


async def require_running(session: AsyncSession) -> None:
    if await is_halted(session):
        raise ExecutionHalted("emergency stop is active")
