"""The closed set of things ARIA can ask the PC to do.

There is no shell, no code, no arbitrary path and no pixel coordinate here, so
a model that is confused or manipulated has no way to express one.
"""

from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

AppId = Annotated[str, Field(pattern=r"^[a-z0-9_-]{1,40}$")]
Ref = Annotated[str, Field(pattern=r"^e\d{1,4}$")]

Key = Literal[
    "enter", "tab", "escape", "backspace", "delete", "home", "end", "pageup", "pagedown",
    "up", "down", "left", "right", "ctrl+a", "ctrl+c", "ctrl+v", "ctrl+z", "ctrl+y",
    "ctrl+f", "ctrl+n", "ctrl+t", "ctrl+w", "ctrl+s",
]


class _Step(BaseModel):
    # An unknown field means the model meant something this step cannot say.
    model_config = ConfigDict(extra="forbid")


class OpenApp(_Step):
    action: Literal["open_app"]
    app: AppId


class FocusApp(_Step):
    action: Literal["focus_app"]
    app: AppId


class Click(_Step):
    action: Literal["click"]
    ref: Ref


class SetText(_Step):
    action: Literal["set_text"]
    ref: Ref
    text: str = Field(max_length=4000)


class PressKey(_Step):
    action: Literal["press_key"]
    key: Key


class Scroll(_Step):
    action: Literal["scroll"]
    ref: Ref
    direction: Literal["up", "down"]


class Wait(_Step):
    action: Literal["wait"]
    seconds: float = Field(ge=0.2, le=5)


class Ask(_Step):
    """Stop and ask MORICE something only he knows."""

    action: Literal["ask"]
    question: str = Field(min_length=1, max_length=400)


class Done(_Step):
    action: Literal["done"]
    summary: str = Field(min_length=1, max_length=4000)
    # Text that must be on screen for the claim to be true. Checked against
    # what the PC reports, not against the model's word.
    expect_text: str = Field(default="", max_length=400)


Step = Annotated[
    Union[OpenApp, FocusApp, Click, SetText, PressKey, Scroll, Wait, Ask, Done],
    Field(discriminator="action"),
]
step_adapter: TypeAdapter[Step] = TypeAdapter(Step)

# Steps that change something on the PC, as opposed to looking or finishing.
MUTATING = frozenset({"click", "set_text", "press_key"})


class Element(BaseModel):
    ref: Ref
    role: str = Field(max_length=40)
    name: str = Field(default="", max_length=300)
    value: str = Field(default="", max_length=4000)
    enabled: bool = True


class Observation(BaseModel):
    """What the companion can see in ONE authorised window. No pixels."""

    id: str = Field(max_length=40)
    app: str = Field(default="", max_length=40)
    title: str = Field(default="", max_length=300)
    elements: list[Element] = Field(default_factory=list, max_length=200)
    # Why there is nothing to show: "excluded", "no allowed window is in front".
    note: str = Field(default="", max_length=300)

    def find(self, ref: str) -> Element | None:
        return next((e for e in self.elements if e.ref == ref), None)

    def visible_text(self) -> str:
        return "\n".join([self.title, *(f"{e.name}\n{e.value}" for e in self.elements)])
