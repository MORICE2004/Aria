"""The loop between this PC and ARIA.

Two threads. The heartbeat runs every second and is how a stop reaches the PC
even in the middle of a step. The worker asks for a step, checks it against
this PC's own rules, does it, and reports what happened.

Off by default: until he switches it on in the panel, nothing is looked at,
nothing is sent and nothing is asked for.
"""

from __future__ import annotations

import logging
import threading
import time

import httpx

from aria_desktop.config import Config
from aria_desktop.guard import Refused
from aria_desktop.windows import Desktop, Stopped

logger = logging.getLogger("aria.desktop")

QUIET_BEFORE_START_S = 1.5      # he has let go of the mouse before ARIA begins
CONTACT_LOST_S = 6.0            # without a heartbeat nobody could stop her, so she stops


class Agent:
    def __init__(self, config: Config, *, client: httpx.Client | None = None, desktop: Desktop | None = None) -> None:
        self.config = config
        self.stop = threading.Event()        # drop the current step
        self.quit = threading.Event()
        self.enabled = False                 # his switch
        self.controlling = False
        self.status = "Off"
        self.halted = False
        self.voice = None                    # talk.Voice, once it exists
        self._stop_untold = False            # he said stop and ARIA has not confirmed it yet
        self._stop_told = threading.Event()
        self._work = threading.Event()
        self._preview = False
        self._task_id = ""
        self._contact = 0.0
        self.http = client or httpx.Client(timeout=httpx.Timeout(90, connect=5))
        self.desktop = desktop or Desktop(allowed=config.apps, home=config.home, stop=self.stop)

    # ---------- his controls ----------

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        if on:
            self.stop.clear()
            self.status = "Ready"
        else:
            self.stop.set()
            self._work.clear()
            self.desktop.target = 0
            self.status = "Off"

    def emergency(self) -> None:
        """Stops here first, without waiting for the network, then everywhere."""
        self.set_enabled(False)
        self.status = "Stopped here. Still telling ARIA to stop the rest."
        self.halted = True
        self._stop_told.clear()
        self._stop_untold = True
        threading.Thread(target=self._tell_stop, daemon=True).start()

    def stop_told(self, wait_s: float) -> bool:
        """Whether ARIA has confirmed the stop everywhere, not only on this PC."""
        return self._stop_told.wait(wait_s)

    def _tell_stop(self) -> None:
        """Tried at once and then with every heartbeat until ARIA confirms it."""
        try:
            code = self._post("stop", timeout=4).status_code
        except httpx.HTTPError:
            return
        if code == 200:
            self._stop_untold = False
            self._stop_told.set()
            self.status = "STOPPED"
        elif code == 401:
            self._stop_untold = False
            self.status = "Stopped here only. This PC is not paired, so the rest was not told."

    def pair(self, code: str, name: str) -> None:
        reply = self.http.post(f"{self.config.api}/computer/device/pair", json={"code": code, "name": name})
        if reply.status_code != 201:
            raise Refused("That code is wrong, used or expired")
        self.config.token = reply.json()["token"]

    # ---------- talking to ARIA ----------

    def _post(self, path: str, **kw) -> httpx.Response:
        return self.http.post(f"{self.config.api}/computer/device/{path}",
                              headers={"X-Aria-Device": self.config.token}, **kw)

    def talk(self, text: str, conversation: str):
        """What he said, as text. The reply arrives word by word."""
        return self.http.stream("POST", f"{self.config.api}/computer/device/talk",
                                headers={"X-Aria-Device": self.config.token},
                                json={"text": text[:2000], "conversation_id": conversation})

    def beat(self) -> None:
        voice = self.voice
        reply = self._post("beat", timeout=4, json={
            "apps": self.config.apps, "observing": self.enabled, "controlling": self.controlling,
            "paused": not self.enabled, "voice": bool(voice and voice.on),
            "listening": bool(voice and voice.listening)})
        if reply.status_code == 401:
            self.set_enabled(False)
            self.status = "Not paired"
            return
        reply.raise_for_status()
        data = reply.json()
        self._contact = time.monotonic()
        self.halted = data["emergency_stop"] or self._stop_untold
        if voice and voice.on:
            voice.tell(data.get("say", []))
        self._preview = data["preview"] and self.enabled
        if self.halted or self._task_id in data["hold"]:
            self.stop.set()
        if data["work"] and self.enabled and not self.halted:
            self._work.set()
        else:
            self._work.clear()

    def _heartbeat(self) -> None:
        while not self.quit.is_set():
            if self.config.token:
                if self._stop_untold:
                    self._tell_stop()
                try:
                    self.beat()
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    if self.controlling and time.monotonic() - self._contact > CONTACT_LOST_S:
                        self.stop.set()
                    if self.enabled:
                        self.status = "ARIA cannot be reached"
                    logger.debug("heartbeat failed: %s", type(exc).__name__)
            self.quit.wait(1)

    # ---------- working ----------

    def _wait_for_quiet(self) -> bool:
        while self.desktop.input.idle_seconds() < QUIET_BEFORE_START_S:
            self.status = "Waiting for you to let go of the mouse and keyboard"
            if self.quit.wait(0.1) or not self.enabled or self.halted:
                return False
        self.desktop.input.settle()
        return True

    def run_task(self) -> None:
        """Work until there is no step to do, he takes over, or it is stopped."""
        if not self._wait_for_quiet():
            return
        self.stop.clear()
        self.controlling = True
        result = None
        idle = 0
        try:
            while self.enabled and not self.halted and not self.quit.is_set():
                self.status = "Thinking"
                self.desktop.allowed = self.config.apps
                screen = self.desktop.observe()
                reply = self._post("next", json={"screen": screen, "result": result})
                reply.raise_for_status()
                order, result = reply.json()["step"], None
                if order is None:
                    # Finished, waiting for him, or a refused step to think about again.
                    self._task_id = ""
                    idle += 1
                    if idle > 1 and not self._work.is_set() or idle > 6:
                        return
                    self.quit.wait(1.1)
                    continue
                idle = 0
                self._task_id = order["task_id"]
                result = self._do(order)
                if result["outcome"] in ("taken_over", "stopped"):
                    self._post("next", json={"screen": {"id": "none"}, "result": result})
                    self.status = "You took control" if result["outcome"] == "taken_over" else "Stopped"
                    self.desktop.target = 0
                    return
        finally:
            self.controlling = False
            self._task_id = ""
            if self.enabled and self.status == "Thinking":
                self.status = "Ready"

    def _do(self, order: dict) -> dict:
        step = order["step"]
        self.status = _describe(step)
        report = {"task_id": order["task_id"], "step_id": order["step_id"], "outcome": "ok", "detail": ""}
        try:
            if step.get("action") in ("open_app", "focus_app") and step.get("app") not in order["allowed_apps"]:
                raise Refused("this task may not use that app")
            report["detail"] = self.desktop.perform(step, order["observation_id"])[:400]
        except Stopped as exc:
            report.update(outcome=str(exc), detail="")
        except Refused as exc:
            report.update(outcome="refused", detail=str(exc)[:400])
        except Exception as exc:  # noqa: BLE001 - a program misbehaving is a failed step, not a dead agent
            logger.warning("step failed: %s", type(exc).__name__)
            report.update(outcome="failed", detail=f"{type(exc).__name__}: {exc}"[:400])
        return report

    def _worker(self) -> None:
        while not self.quit.is_set():
            try:
                if self._preview:
                    picture = self.desktop.picture()
                    if picture:
                        self._post("preview", content=picture)
                if self._work.wait(1):
                    self.run_task()
                    self.quit.wait(1)
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                self.status = "ARIA cannot be reached"
                logger.warning("lost contact: %s", type(exc).__name__)
                self.quit.wait(3)
            except Exception:
                logger.exception("worker error")
                self.quit.wait(3)

    def start(self) -> None:
        for target in (self._heartbeat, self._worker):
            threading.Thread(target=target, daemon=True, name=target.__name__).start()


def _describe(step: dict) -> str:
    return {
        "open_app": f"Opening {step.get('app')}", "focus_app": f"Switching to {step.get('app')}",
        "click": "Pressing a button", "set_text": "Writing", "press_key": f"Pressing {step.get('key')}",
        "scroll": "Scrolling", "wait": "Waiting",
    }.get(step.get("action", ""), "Working")
