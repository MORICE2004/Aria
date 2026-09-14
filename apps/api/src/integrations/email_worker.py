"""Email Auto-Ingest Worker — periodically syncs unread emails into InboundMessage queue."""

import asyncio
import logging
from datetime import datetime, timezone
from sqlalchemy import select

from src.core.config import get_settings
from src.db import SessionMaker
from src.integrations.inbox import read_inbox
from src.models import Contact, InboundMessage, WhatsAppMessage

logger = logging.getLogger(__name__)


class EmailSyncWorker:
    def __init__(self, poll_seconds: float = 120.0):
        self._poll_seconds = poll_seconds
        self._task: asyncio.Task | None = None
        self._stopping = asyncio.Event()

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stopping.clear()
            self._task = asyncio.create_task(self._run(), name="email-sync-worker")
            logger.info("Email auto-sync worker started (every %.1fs)", self._poll_seconds)

    async def stop(self) -> None:
        self._stopping.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None
            logger.info("Email auto-sync worker stopped")

    async def sync_once(self) -> int:
        """Poll IMAP once and enqueue new unread messages."""
        settings = get_settings()
        if not (settings.imap_host and settings.smtp_user and settings.smtp_password):
            return 0

        try:
            emails = await read_inbox(limit=10)
        except Exception as exc:
            logger.warning("Email auto-sync failed: %s", exc)
            return 0

        count = 0
        async with SessionMaker() as session:
            for item in emails:
                sender = item.get("sender", "")
                subject = item.get("subject", "No Subject")
                snippet = item.get("snippet", "")
                date_str = item.get("date", "")

                dedupe_key = f"email_{sender}_{subject}_{date_str}"
                existing = await session.execute(
                    select(InboundMessage).where(InboundMessage.dedupe_key == dedupe_key)
                )
                if existing.scalar_one_or_none() is not None:
                    continue

                # Find or create contact
                contact_res = await session.execute(
                    select(Contact).where(Contact.handle == sender, Contact.channel == "email")
                )
                contact = contact_res.scalar_one_or_none()
                if contact is None:
                    contact = Contact(
                        name=sender.split("<")[0].strip() or sender,
                        handle=sender,
                        channel="email",
                        trust_level="unknown",
                        relationship="unknown",
                    )
                    session.add(contact)
                    await session.flush()

                body = f"Subject: {subject}\n\n{snippet}"
                inbound = InboundMessage(
                    dedupe_key=dedupe_key,
                    channel="email",
                    handle=sender,
                    name=contact.name,
                    body=body,
                    direction="in",
                    status="pending",
                )
                session.add(inbound)

                session.add(WhatsAppMessage(
                    contact_id=contact.id,
                    direction="in",
                    body=body,
                    simulated=False,
                ))
                count += 1

            if count > 0:
                await session.commit()
                logger.info("Email sync ingested %d new email(s)", count)
        return count

    async def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                await self.sync_once()
            except Exception as exc:
                logger.error("Error in email sync loop: %s", exc)
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=self._poll_seconds)
            except asyncio.TimeoutError:
                pass


_worker: EmailSyncWorker | None = None


def start_email_worker(poll_seconds: float = 120.0) -> None:
    global _worker
    if _worker is None:
        _worker = EmailSyncWorker(poll_seconds=poll_seconds)
        _worker.start()


async def stop_email_worker() -> None:
    global _worker
    if _worker is not None:
        await _worker.stop()
        _worker = None
