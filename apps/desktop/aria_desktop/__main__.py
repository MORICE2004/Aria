"""The floating panel. Run with: python -m aria_desktop"""

from __future__ import annotations

import logging
import platform
import queue
import threading
import tkinter as tk
from tkinter import messagebox, simpledialog

import win32api
import win32event
import winerror

from aria_desktop import guard, models
from aria_desktop.agent import Agent
from aria_desktop.config import Config
from aria_desktop.talk import Voice
from aria_desktop.tray import Tray

BACK, TEXT, DIM, GO, STOP = "#0f1720", "#e6edf3", "#8b98a5", "#38bdf8", "#dc2626"
MIC = "#f59e0b"
STATES = {"loading": "Getting my voice ready", "listening": "Listening", "thinking": "Thinking",
          "speaking": "Speaking", "waiting": "Say \"Hey ARIA\""}


class Bubble(tk.Toplevel):
    """A small sign at the corner of the screen while the microphone is open or she speaks."""

    def __init__(self, panel: tk.Tk) -> None:
        super().__init__(panel, bg=BACK, padx=12, pady=8)
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.state_line = tk.Label(self, bg=BACK, font=("Segoe UI", 10, "bold"), anchor="w")
        self.state_line.pack(anchor="w")
        self.words = tk.Label(self, bg=BACK, fg=TEXT, font=("Segoe UI", 10), wraplength=320, justify="left", anchor="w")
        self.bind("<Button-1>", lambda _: panel.voice.press())
        self.words.bind("<Button-1>", lambda _: panel.voice.press())

    def refresh(self, voice: Voice) -> None:
        if voice.state not in STATES:
            self.withdraw()
            return
        self.state_line.config(text=f"{'●' if voice.listening else '○'} {STATES[voice.state]}",
                               fg=MIC if voice.listening else GO)
        words = {"thinking": voice.heard, "speaking": voice.said}.get(voice.state, "")
        if words:
            self.words.config(text=words[-400:])
            self.words.pack(anchor="w")
        else:
            self.words.pack_forget()
        self.update_idletasks()
        x = self.winfo_screenwidth() - self.winfo_reqwidth() - 16
        y = self.winfo_screenheight() - self.winfo_reqheight() - 64
        self.geometry(f"+{x}+{y}")
        self.deiconify()


class Panel(tk.Tk):
    def __init__(self, agent: Agent, voice: Voice) -> None:
        super().__init__()
        self.agent, self.voice = agent, voice
        self.installing = ""
        self.calls: queue.Queue = queue.Queue()      # tray thread -> this thread
        self.title("ARIA companion")
        self.configure(bg=BACK, padx=12, pady=10)
        self.attributes("-topmost", True)
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.withdraw)

        self.status = tk.Label(self, bg=BACK, fg=TEXT, font=("Segoe UI", 11), width=38, anchor="w", wraplength=300,
                               justify="left")
        self.status.grid(row=0, column=0, columnspan=3, sticky="w")
        self.lights = tk.Label(self, bg=BACK, fg=DIM, font=("Segoe UI", 9), anchor="w")
        self.lights.grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 8))

        self.toggle = tk.Button(self, command=self.switch, width=16)
        self.toggle.grid(row=2, column=0, padx=(0, 6))
        self.setup = tk.Button(self, text="Pair this PC", command=self.pair, width=12)
        self.setup.grid(row=2, column=1, padx=(0, 6))
        tk.Button(self, text="STOP", command=agent.emergency, bg=STOP, fg="white", width=8,
                  font=("Segoe UI", 10, "bold")).grid(row=2, column=2)

        apps = tk.Frame(self, bg=BACK)
        apps.grid(row=3, column=0, columnspan=3, sticky="w", pady=(10, 0))
        tk.Label(apps, text="Apps ARIA may use:", bg=BACK, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w")
        for app_id in guard.CATALOGUE:
            on = tk.BooleanVar(value=app_id in agent.config.apps)
            tk.Checkbutton(apps, text=app_id, variable=on, bg=BACK, fg=TEXT, selectcolor=BACK, activebackground=BACK,
                           activeforeground=TEXT,
                           command=lambda a=app_id, v=on: agent.config.set_app(a, v.get())).pack(side="left")

        talk = tk.Frame(self, bg=BACK)
        talk.grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))
        self.voice_button = tk.Button(talk, command=self.switch_voice, width=24)
        self.voice_button.pack(side="left", padx=(0, 6))
        self.talk_button = tk.Button(talk, text="Talk", command=voice.press, width=8)
        self.talk_button.pack(side="left")
        self.free = tk.BooleanVar(value=agent.config.hands_free)
        tk.Checkbutton(self, text="Keep the microphone open for \"Hey ARIA\" (heard on this PC only)",
                       variable=self.free, command=lambda: setattr(agent.config, "hands_free", self.free.get()),
                       bg=BACK, fg=TEXT, selectcolor=BACK, activebackground=BACK, activeforeground=TEXT,
                       ).grid(row=5, column=0, columnspan=3, sticky="w")
        self.words = tk.Label(self, bg=BACK, fg=DIM, font=("Segoe UI", 9), wraplength=340, justify="left", anchor="w")
        self.words.grid(row=6, column=0, columnspan=3, sticky="w")
        self.bubble = Bubble(self)
        self.keys = tk.Label(self, bg=BACK, fg=DIM, font=("Segoe UI", 8), justify="left")
        self.keys.grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 0))

        self.tray = Tray(show=lambda: self.calls.put(self.show), stop=agent.emergency,
                         leave=lambda: self.calls.put(self.leave), talk=voice.press)
        self.tray.start()
        self.tray.ready.wait(5)
        keys = f"Talk: {self.tray.talk_key or 'use the button'}\nPanel: {self.tray.show_key or 'use the tray icon'}"
        self.keys.config(text=f"Stop everything: {self.tray.stop_key}\n{keys}" if self.tray.stop_key else
                         f"No stop key is free on this PC: use the red button.\n{keys}",
                         fg=DIM if self.tray.stop_key else STOP)
        self.refresh()

    def switch(self) -> None:
        if not self.agent.enabled and self.agent.halted:
            messagebox.showinfo("ARIA", "The emergency stop is on. Clear it in ARIA's dashboard first.", parent=self)
            return
        self.agent.set_enabled(not self.agent.enabled)

    def switch_voice(self) -> None:
        if not models.missing(self.agent.config.home):
            self.agent.config.voice = not self.voice.on
            self.voice.switch(self.agent.config.voice)
            return
        if messagebox.askokcancel(
                "ARIA's voice", f"ARIA's voice works on this PC without the internet. It has to be downloaded once: "
                f"{models.TOTAL_MB} MB from the sherpa-onnx project on GitHub.", parent=self):
            self.installing = "Starting the download"
            threading.Thread(target=self._install, daemon=True).start()

    def _install(self) -> None:
        def progress(name: str, part: float) -> None:
            self.installing = f"Downloading her voice: {part:.0%}"

        try:
            models.install(self.agent.config.home, progress)
            self.calls.put(self.switch_voice)
        except models.ModelError as exc:
            self.voice.problem = str(exc)
        finally:
            self.installing = ""

    def pair(self) -> None:
        code = simpledialog.askstring("Pair this PC", "Code from ARIA's dashboard, Computer page:", parent=self)
        if not code:
            return
        try:
            self.agent.pair(code, platform.node() or "Windows PC")
            messagebox.showinfo("ARIA", "Paired. Switch ARIA on here when you want her to use this PC.", parent=self)
        except Exception as exc:  # noqa: BLE001 - shown to him, whatever it is
            messagebox.showerror("ARIA", str(exc), parent=self)

    def show(self) -> None:
        self.deiconify()
        self.lift()

    def leave(self) -> None:
        self.agent.set_enabled(False)
        self.agent.quit.set()
        self.tray.close()
        self.destroy()

    def refresh(self) -> None:
        while not self.calls.empty():
            self.calls.get()()
            if self.agent.quit.is_set():
                return
        agent = self.agent
        paired = bool(agent.config.token)
        status = "Not paired" if not paired else "EMERGENCY STOP is on" if agent.halted else agent.status
        self.status.config(text=status, fg=STOP if agent.halted else TEXT)
        self.lights.config(
            text=f"{'●' if agent.enabled else '○'} can see allowed apps    {'●' if agent.controlling else '○'} in control"
                 f"    {'●' if self.voice.listening else '○'} microphone open",
            fg=MIC if self.voice.listening else GO if agent.enabled else DIM)
        voice, ready = self.voice, not models.missing(agent.config.home)
        self.voice_button.config(
            text=self.installing or ("Set up ARIA's voice" if not ready else
                                     "Switch her voice off" if voice.on else "Switch her voice on"),
            state="disabled" if self.installing or not paired else "normal")
        self.talk_button.config(state="normal" if voice.on else "disabled")
        self.words.config(text=voice.problem or "\n".join(
            f"{who}: {text[-300:]}" for who, text in (("You", voice.heard), ("ARIA", voice.said)) if voice.on and text),
            fg=STOP if voice.problem else DIM)
        self.bubble.refresh(voice)
        self.toggle.config(text="Switch ARIA off" if agent.enabled else "Switch ARIA on",
                           state="normal" if paired else "disabled")
        self.setup.config(text="Pair again" if paired else "Pair this PC")
        self.tray.tell(f"ARIA: {status}" + (", microphone open" if voice.listening else ""))
        self.after(200, self.refresh)


def load_speech(home):
    from aria_desktop.speech import Ears, Mouth       # large, so only when her voice is on

    return Ears(home), Mouth(home)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    only_one = win32event.CreateMutex(None, False, "AriaDesktopCompanion")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        print("ARIA's companion is already running. Look for it next to the clock.")
        return
    agent = Agent(Config())
    voice = Voice(agent, load=lambda: load_speech(agent.config.home))
    voice.switch(agent.config.voice and not models.missing(agent.config.home))
    agent.start()
    voice.start()
    Panel(agent, voice).mainloop()
    del only_one


if __name__ == "__main__":
    main()
