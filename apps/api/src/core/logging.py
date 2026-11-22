"""Central logging setup.

One consistent format for the whole app. Modules get a logger with
`logging.getLogger(__name__)` — never `print()` — so output carries a
timestamp, level, and the module it came from, and can be filtered by level.
"""

import logging
import re

from src.core.config import get_settings

_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"

# A Telegram bot token is part of every Bot API URL
# (https://api.telegram.org/bot<id>:<secret>/sendMessage), and httpx logs each
# request URL at INFO. Without this, every alert ARIA sent would write the bot
# token into the log file in plain text.
_BOT_TOKEN = re.compile(r"(/bot)\d{5,}:[A-Za-z0-9_-]{20,}")


def redact(text: str) -> str:
    return _BOT_TOKEN.sub(r"\1<redacted>", text)


class RedactSecrets(logging.Filter):
    """Rewrite each record's final message with secrets removed."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, ()
        return True


def configure_logging() -> None:
    """Configure the root logger. Called once at application startup."""
    logging.basicConfig(level=get_settings().log_level.upper(), format=_FORMAT)
    for handler in logging.getLogger().handlers:
        handler.addFilter(RedactSecrets())
    # Quiet down noisy third-party loggers; our own logs stay at the chosen level.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # httpx logs every request URL at INFO; keep it to warnings as a second
    # guard on top of the redaction filter.
    logging.getLogger("httpx").setLevel(logging.WARNING)
