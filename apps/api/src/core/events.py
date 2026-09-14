"""ARIA Centralized Event Bus.

Provides a thread-safe, async event stream for real-time application state:
- Typed event schemas with correlation IDs
- In-memory circular buffer (last 100 events) for reconnection catch-up
- Zero-overhead broadcast to active SSE / WebSocket listeners
- Fast filtering and operational timeline queries (zero private chain-of-thought)
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
import logging
from typing import Any, Optional
import uuid

logger = logging.getLogger(__name__)


class AriaEventType(str, Enum):
    # Messaging & WhatsApp
    MESSAGE_RECEIVED = "MESSAGE_RECEIVED"
    CONVERSATION_STARTED = "CONVERSATION_STARTED"
    CONTEXT_RETRIEVED = "CONTEXT_RETRIEVED"
    MEMORY_RETRIEVED = "MEMORY_RETRIEVED"
    ARIA_THINKING = "ARIA_THINKING"
    BEHAVIOR_DECISION = "BEHAVIOR_DECISION"
    RESPONSE_GENERATED = "RESPONSE_GENERATED"
    ACTION_AUTHORIZED = "ACTION_AUTHORIZED"
    MESSAGE_SENDING = "MESSAGE_SENDING"
    MESSAGE_SENT = "MESSAGE_SENT"
    MESSAGE_FAILED = "MESSAGE_FAILED"

    # Browser & Tools
    BROWSER_STARTED = "BROWSER_STARTED"
    BROWSER_COMPLETED = "BROWSER_COMPLETED"

    # Tasks & Execution
    TASK_STARTED = "TASK_STARTED"
    TASK_COMPLETED = "TASK_COMPLETED"

    # Continuous Learning
    LEARNING_STARTED = "LEARNING_STARTED"
    LEARNING_COMPLETED = "LEARNING_COMPLETED"

    # Voice & Interaction
    VOICE_STARTED = "VOICE_STARTED"
    VOICE_ENDED = "VOICE_ENDED"

    # System Status
    ERROR = "ERROR"
    SYSTEM_ONLINE = "SYSTEM_ONLINE"
    SYSTEM_OFFLINE = "SYSTEM_OFFLINE"


@dataclass
class AriaEvent:
    """A discrete operational event emitted by ARIA."""
    id: str = field(default_factory=lambda: f"evt_{uuid.uuid4().hex[:12]}")
    timestamp: str = field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )
    type: AriaEventType = AriaEventType.MESSAGE_RECEIVED
    source: str = "SYSTEM"  # e.g., WHATSAPP, MEMORY, BEHAVIOR, GATEWAY, BROWSER, TASK, VOICE
    status: str = "info"    # info, active, success, warning, error
    summary: str = ""       # Human-readable concise operational description
    correlation_id: Optional[str] = None  # Traceable task / message ID
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["type"] = self.type.value if isinstance(self.type, AriaEventType) else str(self.type)
        return data


class EventBus:
    """Singleton in-memory broadcast bus with ring buffer for recent event replay."""

    def __init__(self, max_history: int = 100) -> None:
        self._subscribers: set[asyncio.Queue[AriaEvent]] = set()
        self._history: deque[AriaEvent] = deque(maxlen=max_history)

    def subscribe(self) -> asyncio.Queue[AriaEvent]:
        """Register a new client listener queue."""
        q: asyncio.Queue[AriaEvent] = asyncio.Queue(maxsize=128)
        self._subscribers.add(q)
        logger.debug("EventBus subscriber added (total: %d)", len(self._subscribers))
        return q

    def unsubscribe(self, q: asyncio.Queue[AriaEvent]) -> None:
        """Unregister a client listener queue."""
        self._subscribers.discard(q)
        logger.debug("EventBus subscriber removed (total: %d)", len(self._subscribers))

    def publish(self, event: AriaEvent) -> None:
        """Broadcast an event to all subscribers and append to history."""
        self._history.append(event)
        to_remove = set()
        for q in self._subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # Discard oldest to prevent slow consumers blocking
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    to_remove.add(q)
            except Exception:
                to_remove.add(q)

        for dead in to_remove:
            self._subscribers.discard(dead)

    def get_recent(
        self, limit: int = 50, correlation_id: Optional[str] = None
    ) -> list[AriaEvent]:
        """Return recent events from memory, optionally filtered by correlation_id."""
        events = list(self._history)
        if correlation_id:
            events = [e for e in events if e.correlation_id == correlation_id]
        return events[-limit:]


# Global singleton instance
_bus = EventBus()


def get_event_bus() -> EventBus:
    return _bus


def emit_event(
    type: AriaEventType | str,
    source: str,
    summary: str,
    *,
    status: str = "info",
    correlation_id: Optional[str] = None,
    payload: Optional[dict[str, Any]] = None,
) -> AriaEvent:
    """Convenience helper to construct and publish an event to the global bus."""
    if isinstance(type, str):
        try:
            event_type = AriaEventType(type)
        except ValueError:
            event_type = AriaEventType.MESSAGE_RECEIVED
    else:
        event_type = type

    event = AriaEvent(
        type=event_type,
        source=source,
        status=status,
        summary=summary,
        correlation_id=correlation_id,
        payload=payload or {},
    )
    _bus.publish(event)
    return event
