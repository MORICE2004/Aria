"""May this step run?

A pure function of the task, the step and the screen, so every rule can be
tested without a PC. The first rule that matches wins, strictest first.

Two things it deliberately does not trust: the model's own description of a
step, and anything written on the screen. It judges what the step would touch.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from src.computer.actions import MUTATING, Observation, Step


class Verdict(str, Enum):
    ALLOW = "allow"
    ASK = "ask"      # runs only after MORICE says yes to this exact step
    DENY = "deny"


@dataclass(frozen=True)
class Ruling:
    verdict: Verdict
    reason: str


# Controls whose effect reaches other people, money or the machine, or cannot
# be undone. English and Kiswahili, matched as whole words on the control name.
_CONSEQUENTIAL = re.compile(
    r"\b(send|submit|pay|buy|purchase|order|checkout|transfer|withdraw|deposit|delete|remove|erase|"
    r"discard|don'?t save|format|uninstall|install|sign|accept|agree|authori[sz]e|publish|post|share|"
    r"reply|confirm|apply|overwrite|replace|save|reset|shut ?down|restart|close|sign ?out|log ?out|"
    r"ok|okay|yes|proceed|bid|book|place|donate|subscribe|empty|"
    r"tuma|lipa|futa|nunua|kubali|thibitisha|ndiyo|ndio|endelea|sawa)\b",
    re.IGNORECASE,
)
# Asked about when clicked, but on too many harmless pages to hold up Enter.
_CLICK_ONLY = re.compile(r"\b(clear|continue|allow)\b", re.IGNORECASE)

# Never typed by ARIA, whoever asks: long digit runs (cards, accounts, codes)
# and anything labelled as a secret.
_SECRET_TEXT = re.compile(
    r"(?:\d[ -]?){13,19}|\b(password|passcode|otp|cvv|pin code|secret key|api key|nywila)\b\s*[:=]",
    re.IGNORECASE,
)
_SECRET_FIELD = re.compile(
    r"\b(password|passcode|pin|otp|cvv|cvc|card number|account number|security code|"
    r"verification code|one[- ]time|nywila)\b",
    re.IGNORECASE,
)

_KEYS_NEEDING_APPROVAL = {"ctrl+s", "ctrl+w", "ctrl+v", "delete", "backspace"}


def judge(step: Step, *, allowed_apps: list[str], screen: Observation | None) -> Ruling:
    kind = step.action
    if kind in ("ask", "done", "wait"):
        return Ruling(Verdict.ALLOW, "does not touch the PC")

    if kind in ("open_app", "focus_app"):
        if step.app not in allowed_apps:
            return Ruling(Verdict.DENY, f"'{step.app}' is not an app MORICE allowed for this task")
        return Ruling(Verdict.ALLOW, f"'{step.app}' is allowed for this task")

    if screen is None or not screen.app:
        return Ruling(Verdict.DENY, "no authorised window is in front")
    if screen.app not in allowed_apps:
        return Ruling(Verdict.DENY, f"the window in front is '{screen.app}', which this task may not use")

    target = None
    if kind in ("click", "set_text", "scroll"):
        target = screen.find(step.ref)
        if target is None:
            return Ruling(Verdict.DENY, f"{step.ref} is not on the current screen")
        if not target.enabled and kind in MUTATING:
            return Ruling(Verdict.DENY, f"'{target.name or step.ref}' is disabled")

    if kind == "set_text":
        if _SECRET_FIELD.search(target.name):
            return Ruling(Verdict.DENY, "ARIA never fills in passwords, codes or card details")
        if _SECRET_TEXT.search(step.text):
            return Ruling(Verdict.DENY, "the text looks like a password, code or card number")
        return Ruling(Verdict.ALLOW, "types into an authorised window")

    # A calculator's Clear and Backspace lose nothing.
    calculator = screen.app == "calculator"
    if kind == "click" and (_CONSEQUENTIAL.search(target.name)
                            or not calculator and _CLICK_ONLY.search(target.name)):
        return Ruling(Verdict.ASK, f"'{target.name}' may be hard to undo")
    if kind == "press_key":
        if step.key in _KEYS_NEEDING_APPROVAL and not (calculator and step.key in ("delete", "backspace")):
            return Ruling(Verdict.ASK, f"{step.key} can save, close, paste or delete")
        # Enter presses whatever is in focus, so a dialog with a consequential
        # button gets the same question as clicking it.
        if step.key == "enter" and any(
            e.role == "Button" and _CONSEQUENTIAL.search(e.name) for e in screen.elements
        ):
            return Ruling(Verdict.ASK, "Enter may press a button that is hard to undo")
    return Ruling(Verdict.ALLOW, "inside an authorised window")
