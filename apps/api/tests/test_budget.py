"""Spending limits: reached means free and local, never silently over."""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.core.config import get_settings
from src.db import Base
from src.llm import costs, router
from src.llm.base import LLMProvider, Usage
from src.models import ModelUsage


class Fake(LLMProvider):
    def __init__(self, name):
        self.name = name

    async def stream_chat(self, messages, system):
        yield self.name
        self.last_usage = Usage(input_tokens=1_000_000, output_tokens=0)


def _cloud(session):
    return router._UsageRecordingProvider(Fake("cloud"), session, ("claude", "claude-sonnet-5", "cloud"))


async def _session():
    engine = create_async_engine("sqlite+aiosqlite://", connect_args={"check_same_thread": False},
                                 poolclass=StaticPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)()


@pytest.fixture
def limits(monkeypatch):
    local = router.Routed(provider=Fake("local"), tier=router.Tier.LOCAL_FAST, model="llama")
    monkeypatch.setattr(router.ModelRouter, "_build", lambda self, tier: local)

    def set_to(day=0.0, month=0.0):
        monkeypatch.setattr(get_settings(), "cloud_daily_budget_usd", day)
        monkeypatch.setattr(get_settings(), "cloud_monthly_budget_usd", month)

    set_to()
    return set_to


async def _ask(provider):
    return "".join([c async for c in provider.stream_chat([], system="")])


@pytest.mark.asyncio
async def test_without_a_limit_nothing_changes(limits):
    async with await _session() as s:
        assert await _ask(_cloud(s)) == "cloud"
        assert await _ask(_cloud(s)) == "cloud"


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [{"day": 1.0}, {"month": 1.0}])
async def test_at_the_limit_work_moves_to_the_free_model(limits, limit):
    limits(**limit)
    async with await _session() as s:
        assert await _ask(_cloud(s)) == "cloud"      # $3, which goes past the limit
        assert await _ask(_cloud(s)) == "local"
        assert (await costs.budget(s))["day"]["spent_usd"] == 3.0   # the local call cost nothing


@pytest.mark.asyncio
async def test_with_no_local_model_it_stops_rather_than_overspends(limits, monkeypatch):
    limits(day=1.0)
    monkeypatch.setattr(router.ModelRouter, "_build", lambda self, tier: None)
    async with await _session() as s:
        s.add(ModelUsage(provider="claude", model="m", tier="cloud", task_class="", input_tokens=1,
                         output_tokens=1, estimated_cost_usd=2.0))
        await s.commit()
        with pytest.raises(router.BudgetReached):
            await _ask(_cloud(s))
