"""The loop, with a pretend server and a pretend desktop."""

import json
import threading
import time

import httpx
import pytest

from aria_desktop import agent as agent_module
from aria_desktop.agent import Agent
from aria_desktop.config import Config
from aria_desktop.guard import Refused
from aria_desktop.windows import Stopped


class FakeInput:
    def idle_seconds(self):
        return 99

    def settle(self):
        pass


class FakeDesktop:
    def __init__(self, effect=None):
        self.done, self.target, self.allowed, self.input = [], 0, [], FakeInput()
        self.effect = effect

    def observe(self):
        return {"id": "o1", "app": "notepad", "title": "t", "elements": []}

    def perform(self, step, observation_id):
        if self.effect:
            raise self.effect
        self.done.append(step)
        return "ok"


@pytest.fixture
def make(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_module, "QUIET_BEFORE_START_S", 0)

    def build(steps=(), beat=None, effect=None):
        seen, queue = [], list(steps)

        def answer(request: httpx.Request):
            path = request.url.path.rsplit("/", 1)[-1]
            body = json.loads(request.content) if request.content else {}
            seen.append((path, body))
            if path == "beat":
                return httpx.Response(200, json={"emergency_stop": False, "hold": [], "work": False, "preview": False,
                                                 **(beat or {})})
            if path == "next":
                return httpx.Response(200, json={"step": queue.pop(0) if queue else None})
            return httpx.Response(200, json={"emergency_stop": True})

        config = Config(tmp_path)
        config.token = "device-token"
        a = Agent(config, client=httpx.Client(transport=httpx.MockTransport(answer)), desktop=FakeDesktop(effect))
        a.quit.wait = lambda s=0: False
        a.seen = seen
        return a

    return build


def order(step, allowed=("notepad",)):
    return {"task_id": "t1", "step_id": "s1", "step": step, "observation_id": "o1", "allowed_apps": list(allowed)}


CLICK = {"action": "click", "ref": "e1"}


def test_off_means_nothing_is_seen_sent_or_done(make):
    a = make([order(CLICK)])
    a.run_task()
    assert a.seen == [] and a.desktop.done == []


def test_does_steps_and_reports_them(make):
    a = make([order(CLICK)])
    a.set_enabled(True)
    a.run_task()
    assert a.desktop.done == [CLICK]
    assert [b["result"]["outcome"] for p, b in a.seen if b.get("result")] == ["ok"]
    assert a.controlling is False


@pytest.mark.parametrize("effect, outcome", [
    (Stopped("taken_over"), "taken_over"), (Stopped("stopped"), "stopped"),
    (Refused("no"), "refused"), (RuntimeError("boom"), "failed"),
])
def test_every_ending_is_reported_honestly(make, effect, outcome):
    a = make([order(CLICK)], effect=effect)
    a.set_enabled(True)
    a.run_task()
    assert [b["result"]["outcome"] for p, b in a.seen if b.get("result")] == [outcome]


def test_taking_over_ends_the_run_even_if_more_steps_wait(make):
    a = make([order(CLICK), None, order(CLICK)], effect=Stopped("taken_over"))
    a.set_enabled(True)
    a.run_task()
    assert len([p for p, _ in a.seen if p == "next"]) == 2


def test_the_server_cannot_open_an_app_outside_the_task(make):
    a = make([order({"action": "open_app", "app": "calculator"})])
    a.set_enabled(True)
    a.run_task()
    assert a.desktop.done == []


def test_a_stop_from_the_server_reaches_a_running_step(make):
    a = make(beat={"emergency_stop": True})
    a.set_enabled(True)
    a.beat()
    assert a.stop.is_set() and a.halted


def test_a_paused_task_drops_its_step_but_other_tasks_do_not(make):
    a = make(beat={"hold": ["t1"]})
    a.set_enabled(True)
    a._task_id = "t2"
    a.beat()
    assert not a.stop.is_set()
    a._task_id = "t1"
    a.beat()
    assert a.stop.is_set()


def test_emergency_stops_here_before_the_network_answers(make, monkeypatch):
    a = make()
    a.set_enabled(True)
    gate = threading.Event()
    monkeypatch.setattr(a, "_tell_stop", gate.wait)
    a.emergency()
    assert a.stop.is_set() and not a.enabled
    gate.set()


def test_the_token_is_not_readable_on_disk(make):
    a = make()
    assert "device-token" not in a.config.path.read_text("utf-8")
    assert Config(a.config.home).token == "device-token"


def test_plain_http_is_only_for_this_pc(tmp_path):
    config = Config(tmp_path)
    assert config.api.startswith("http://127.0.0.1")
    config._data["api"] = "http://192.168.1.5:8000"
    with pytest.raises(ValueError):
        _ = config.api


def test_a_stop_is_sent_until_aria_has_heard_it(make):
    a = make()
    answers = [httpx.ConnectError("down"), httpx.ConnectError("down"), httpx.Response(200, json={"emergency_stop": True})]

    def flaky(path, **kw):
        if path == "beat":
            return httpx.Response(200, request=httpx.Request("POST", "http://x"),
                                  json={"emergency_stop": False, "hold": [], "work": True, "preview": False})
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    a._post = flaky
    a.emergency()
    time.sleep(0.1)
    assert not a.stop_told(0) and "Still telling" in a.status
    a.set_enabled(True)
    a.beat()
    assert a.halted and not a._work.is_set()        # his stop stands even if ARIA says otherwise
    a._tell_stop()
    assert not a.stop_told(0)
    a._tell_stop()
    assert a.stop_told(0) and a.status == "STOPPED"
