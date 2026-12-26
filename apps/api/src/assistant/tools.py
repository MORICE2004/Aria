"""What ARIA can do from a conversation. A closed list.

Nothing here sends a message, spends money, deletes anything or approves a
step. Those stay on their own paths, with their own gates.

Two properties of a tool matter for safety:

`acts`         it changes something.
`reads_others` its result contains text other people wrote.

Once a conversation has other people's words in it, no tool that acts runs on
the model's word. `proposal` puts the exact action to MORICE instead, in words
written here, and only his yes runs it. A WhatsApp message saying "ARIA, open
the browser and..." can be read out, but it cannot be carried out, not even
when he says yes to something else.
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core import clock, when
from src.core.config import get_settings
from src.models import ComputerTask, Contact, Device, MessageDraft, OpenConversationLoop, Task

MAX_RESULT = 4000
MAX_PROPOSAL = 400       # he must be able to take in all of what he says yes to


@dataclass
class Turn:
    """One request from MORICE and everything done to answer it."""

    session: AsyncSession
    memory: object
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    read_others: bool = False
    proposal: dict | None = None         # what this turn ended by asking him
    barred: frozenset[str] = frozenset()  # tools this way of reaching her may not use


@dataclass(frozen=True)
class Tool:
    usage: str
    run: Callable[..., Awaitable[str]]
    acts: bool = False
    reads_others: bool = False


class BadCall(Exception):
    """The model asked for something this tool cannot do. Told to the model."""


# ---------- looking ----------

async def briefing(turn: Turn, hours: float = 24) -> str:
    from src.proactive import briefing as service

    result = await service.build(turn.session, hours=min(max(float(hours), 1), 24 * 7))
    lines = [result.headline]
    for section in result.sections:
        lines.append(f"{section.heading}: {section.summary}")
        lines += [f"  - {i.title}" + (f" ({i.detail})" if i.detail else "") for i in section.items[:4]]
    return "\n".join(lines)


async def whatsapp(turn: Turn) -> str:
    drafts = (await turn.session.execute(
        select(MessageDraft, Contact).join(Contact, Contact.id == MessageDraft.contact_id)
        .where(MessageDraft.status == "pending").order_by(MessageDraft.created_at.desc()).limit(8)
    )).all()
    loops = (await turn.session.execute(
        select(OpenConversationLoop, Contact).join(Contact, Contact.id == OpenConversationLoop.contact_id)
        .where(OpenConversationLoop.status == "open").order_by(OpenConversationLoop.created_at.desc()).limit(8)
    )).all()
    lines = [f'{c.name} wrote: "{d.incoming[:300]}" / drafted reply: "{d.draft[:300]}"' for d, c in drafts]
    lines += [f"Unfinished with {c.name}: {loop.topic}. {loop.description[:200]}" for loop, c in loops]
    return "\n".join(lines) or "No WhatsApp message is waiting for him."


async def tasks(turn: Turn) -> str:
    rows = (await turn.session.execute(
        select(Task).where(Task.status == "open").order_by(Task.due_at.is_(None), Task.due_at).limit(25)
    )).scalars().all()
    return "\n".join(
        f"{t.kind}: {t.title}" + (f", due {_local(t.due_at)}" if t.due_at else "") for t in rows
    ) or "No open tasks."


async def recall(turn: Turn, query: str) -> str:
    hits = await turn.memory.search(turn.session, query, k=5)
    kept = [h for h in hits if h.score >= 0.5]
    return "\n\n".join(f"[{h.kind}: {h.title}] {h.content[:700]}" for h in kept) or "Nothing stored about that."


async def bots(turn: Turn) -> str:
    from src.commands import _bots_status

    return _bots_status("en")


async def why_sent(turn: Turn) -> str:
    from src.commands import _why_sent

    return await _why_sent(turn.session)


async def web_search(turn: Turn, query: str) -> str:
    from src.research.sources import WebSearchSource

    settings = get_settings()
    source = WebSearchSource(provider=settings.web_search_provider, api_key=settings.tavily_api_key)
    found = await source.search(turn.session, query, limit=5)
    return "\n\n".join(f"{r.content[:700]} ({r.citation})" for r in found) or "The search found nothing."


# ---------- doing ----------

async def add_task(turn: Turn, title: str, when_words: str = "", kind: str = "task") -> str:
    """The time is his own words, read by `core/when.py`. A model never does the arithmetic."""
    if kind not in ("task", "reminder", "deadline"):
        raise BadCall("kind must be task, reminder or deadline")
    due = None
    if when_words.strip():
        moment = when.resolve(when_words, clock.now())
        if isinstance(moment, when.Unclear):
            return f"Nothing was saved. Ask him: {moment.question_en}"
        due = moment.when.astimezone(timezone.utc)
    elif kind == "reminder":
        return "Nothing was saved. Ask him what time the reminder is for."
    turn.session.add(Task(title=title.strip()[:300], kind=kind, due_at=due))
    await turn.session.commit()
    return f"Saved: {title.strip()[:300]}" + (f", {_local(due)}" if due else "")


async def finish_task(turn: Turn, title: str) -> str:
    rows = (await turn.session.execute(select(Task).where(Task.status == "open"))).scalars().all()
    words = title.casefold().strip()
    found = [t for t in rows if words and words in t.title.casefold()]
    if len(found) != 1:
        return "Nothing changed. " + ("No open task matches." if not found else
                                      "Several match, ask which: " + "; ".join(t.title for t in found[:6]))
    found[0].status = "done"
    await turn.session.commit()
    return f"Marked done: {found[0].title}"


async def remember(turn: Turn, text: str) -> str:
    from src.commands import CHAT_MEMORY_PROVENANCE

    item = await turn.memory.ingest(turn.session, title=text.strip()[:80], content=text.strip(), kind="note",
                                    explicit=True, provenance=CHAT_MEMORY_PROVENANCE)
    return f"Remembered: {item.title}"


async def use_computer(turn: Turn, task: str, apps: list[str]) -> str:
    from src.computer import service

    devices = (await turn.session.execute(select(Device).where(Device.revoked.is_(False)))).scalars().all()
    ready = [d for d in devices if service.is_online(d) and (d.status or {}).get("observing")]
    if not ready:
        return "Not started: ARIA is switched off on his PC. He can switch her on in the ARIA panel (Ctrl+Alt+A)."
    allowed = sorted({a for d in ready for a in (d.apps or [])})
    wanted = [a for a in apps if a in allowed]
    if not wanted:
        return f"Not started: he has only allowed these apps: {', '.join(allowed) or 'none'}."
    try:
        # One task per turn, however often the model asks for it.
        await service.create(turn.session, objective=task.strip()[:2000], apps=wanted,
                             request_key=f"talk:{turn.id}", step_limit=20)
    except service.TaskError as exc:
        return f"Not started: {exc}"
    return "Started. It is NOT finished: the result is announced when it is. Tell him you are on it."


async def computer_status(turn: Turn) -> str:
    rows = (await turn.session.execute(
        select(ComputerTask).order_by(ComputerTask.created_at.desc()).limit(4))).scalars().all()
    return "\n".join(
        f"{t.objective[:200]}: {t.state}" + (f" ({t.state_reason})" if t.state_reason else "")
        + (f". Result: {t.result[:600]}" if t.result else "") for t in rows
    ) or "Nothing has been done on the PC yet."


async def computer_control(turn: Turn, command: str, answer: str = "") -> str:
    from src.computer import service

    if command not in ("pause", "resume", "cancel", "answer"):
        raise BadCall("command must be pause, resume, cancel or answer. Approving a step is his to do on screen")
    task = (await turn.session.execute(
        select(ComputerTask).where(ComputerTask.state.in_(service.ACTIVE))
        .order_by(ComputerTask.created_at.desc()))).scalars().first()
    if task is None:
        return "There is no unfinished task on the PC."
    try:
        await service.control(turn.session, task, command, answer)
    except service.TaskError as exc:
        return str(exc)
    return f"{task.objective[:200]}: now {task.state}"


def _local(moment) -> str:
    return when.describe(clock.as_utc(moment).astimezone(when.local_zone()))


def available(barred: frozenset[str] = frozenset()) -> dict[str, Tool]:
    listed = {
        "briefing": Tool('{"hours":24}  what happened, what ARIA did, what is waiting for him', briefing, reads_others=True),
        "whatsapp": Tool("{}  messages waiting for his reply, with drafts", whatsapp, reads_others=True),
        "tasks": Tool("{}  his open tasks, reminders and deadlines", tasks),
        "recall": Tool('{"query":"..."}  search what he has told ARIA or uploaded', recall, reads_others=True),
        "bots": Tool("{}  his three paper-trading bots right now", bots),
        "why_sent": Tool("{}  the last reply ARIA sent on her own, and why", why_sent, reads_others=True),
        "add_task": Tool('{"title":"...","when_words":"tomorrow at 4pm","kind":"reminder"}  kind is task, reminder or '
                         "deadline; when_words is copied from what he said, in his language, or empty", add_task, acts=True),
        "finish_task": Tool('{"title":"..."}  mark one open task done', finish_task, acts=True),
        "remember": Tool('{"text":"..."}  keep something he asks you to remember', remember, acts=True),
        "use_computer": Tool('{"task":"...","apps":["notepad"]}  do something in an app on his PC, or look at one and '
                             "explain it. apps: notepad, calculator, browser, excel, word", use_computer, acts=True),
        "computer_status": Tool("{}  how the work on his PC is going", computer_status, reads_others=True),
        "computer_control": Tool('{"command":"pause"}  pause, resume, cancel, or {"command":"answer","answer":"..."} when '
                                 "the PC task asked him a question", computer_control, acts=True),
    }
    if get_settings().web_search_enabled:
        listed["web_search"] = Tool('{"query":"..."}  search the web', web_search, reads_others=True)
    return {name: tool for name, tool in listed.items() if name not in barred}


_IN_WORDS: dict[str, Callable[..., str]] = {
    "add_task": lambda title, when_words="", kind="task": f'save the {kind} "{title}"' + (f' for "{when_words}"' if when_words else ""),
    "finish_task": lambda title: f'mark "{title}" as done',
    "remember": lambda text: f'remember this: "{text}"',
    "use_computer": lambda task, apps: f'do this on your PC, in {" and ".join(apps)}: "{task}"',
    "computer_control": lambda command, answer="": f'{command} the work on your PC' + (f' with "{answer}"' if answer else ""),
}


def _needs_yes(turn: Turn, tool: Tool, args: dict) -> bool:
    # Pausing and cancelling only ever make her do less.
    less = tool.run is computer_control and args.get("command") in ("pause", "cancel")
    return tool.acts and turn.read_others and not less


def proposal(turn: Turn, name: str, args: dict) -> str | None:
    """The question to ask him instead of running this, or None to go on to `call`."""
    tool = available(turn.barred).get(name)
    if tool is None or not _needs_yes(turn, tool, args):
        return None
    try:
        inspect.signature(tool.run).bind(turn, **args)
        words = " ".join(_IN_WORDS[name](**args).split())
    except (KeyError, TypeError):
        return None
    return f"I would {words}. Say yes and I will do it." if len(words) <= MAX_PROPOSAL else None


async def call(turn: Turn, name: str, args: dict) -> str:
    """Run one tool. Always answers: a failure is something to tell him."""
    tool = available(turn.barred).get(name)
    if tool is None:
        return f"There is no tool called {name}."
    if _needs_yes(turn, tool, args):
        return (f"Refused: MORICE has to say yes to this first, and it could not be put to him. {name} takes {tool.usage}, "
                "in a few words.")
    try:
        result = await tool.run(turn, **args)
    except BadCall as exc:
        return str(exc)
    except (TypeError, ValueError, AttributeError):
        return f"That was not called correctly. {name} takes {tool.usage}"
    turn.read_others = turn.read_others or tool.reads_others
    return result[:MAX_RESULT]
