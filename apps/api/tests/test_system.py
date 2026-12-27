"""The PC's own readings: real ones, or nothing."""

import sys

import pytest

from src.routers.system import cpu_between


def test_processor_use_is_what_happened_between_two_looks():
    assert cpu_between((100, 1000), (150, 1200)) == 75.0
    assert cpu_between(None, (150, 1200)) is None
    assert cpu_between((150, 1200), (150, 1200)) is None


@pytest.mark.skipif(sys.platform != "win32", reason="reads Windows")
def test_the_readings_are_this_pcs(client):
    client.get("/system")
    now = client.get("/system").json()
    assert 0 < now["memory_pct"] <= 100 and now["memory_free_gb"] >= 0
    assert 0 < now["disk_pct"] < 100 and now["disk_free_gb"] > 0
    assert now["up_seconds"] > 0
    assert now["cpu_pct"] is None or 0 <= now["cpu_pct"] <= 100
