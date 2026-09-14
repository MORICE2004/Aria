import pytest
from src.core.events import AriaEventType, emit_event, get_event_bus


@pytest.mark.asyncio
async def test_event_bus_publish_and_subscribe():
    bus = get_event_bus()
    queue = bus.subscribe()

    evt = emit_event(
        AriaEventType.MESSAGE_RECEIVED,
        source="TEST",
        summary="Test message",
        correlation_id="corr_test_123",
        payload={"foo": "bar"},
    )

    received = await queue.get()
    assert received.id == evt.id
    assert received.type == AriaEventType.MESSAGE_RECEIVED
    assert received.source == "TEST"
    assert received.correlation_id == "corr_test_123"

    bus.unsubscribe(queue)


@pytest.mark.asyncio
async def test_event_bus_recent_and_correlation_filter():
    bus = get_event_bus()
    emit_event(
        AriaEventType.ARIA_THINKING,
        source="TEST",
        summary="Thinking 1",
        correlation_id="corr_task_A",
    )
    emit_event(
        AriaEventType.TASK_COMPLETED,
        source="TEST",
        summary="Done 2",
        correlation_id="corr_task_B",
    )

    recent = bus.get_recent(limit=10, correlation_id="corr_task_A")
    assert any(e.summary == "Thinking 1" for e in recent)
    assert not any(e.summary == "Done 2" for e in recent)
