"""This PC's settings, kept on this PC.

`.local/` is git-ignored. The device token is encrypted with Windows' own data
protection, so it is useless on another PC or to another Windows user.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from urllib.parse import urlsplit

import win32crypt

from aria_desktop import guard

HOME = Path(__file__).resolve().parents[1] / ".local"


class Config:
    def __init__(self, home: Path = HOME) -> None:
        self.home = home
        self.path = home / "config.json"
        home.mkdir(parents=True, exist_ok=True)
        self._data = json.loads(self.path.read_text("utf-8")) if self.path.exists() else {}

    def _save(self) -> None:
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._data, indent=2), "utf-8")
        temporary.replace(self.path)

    @property
    def api(self) -> str:
        """Where ARIA is. Plain http is only accepted on this very machine."""
        url = self._data.get("api", "http://127.0.0.1:8000").rstrip("/")
        parts = urlsplit(url)
        if parts.scheme != "https" and parts.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("ARIA must be reached over https unless she runs on this PC")
        return url

    @property
    def apps(self) -> list[str]:
        return [a for a in self._data.get("apps", list(guard.DEFAULT_APPS)) if a in guard.CATALOGUE]

    def set_app(self, app_id: str, allowed: bool) -> None:
        apps = [a for a in self.apps if a != app_id]
        self._data["apps"] = [*apps, app_id] if allowed else apps
        self._save()

    @property
    def voice(self) -> bool:
        return bool(self._data.get("voice"))

    @voice.setter
    def voice(self, on: bool) -> None:
        self._data["voice"] = on
        self._save()

    @property
    def hands_free(self) -> bool:
        """He chose to leave the microphone open for "Hey ARIA"."""
        return bool(self._data.get("hands_free"))

    @hands_free.setter
    def hands_free(self, on: bool) -> None:
        self._data["hands_free"] = on
        self._save()

    @property
    def token(self) -> str:
        blob = self._data.get("token")
        if not blob:
            return ""
        return win32crypt.CryptUnprotectData(base64.b64decode(blob), None, None, None, 0)[1].decode()

    @token.setter
    def token(self, value: str) -> None:
        blob = win32crypt.CryptProtectData(value.encode(), "ARIA device", None, None, None, 0) if value else b""
        self._data["token"] = base64.b64encode(blob).decode()
        self._save()
