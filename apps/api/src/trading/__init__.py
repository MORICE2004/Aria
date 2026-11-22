"""ARIA's trading supervisor: observing three PAPER bots, never trading.

ARIA is the observability and operations layer here, not a fourth strategy.
Nothing in this package can place, modify or cancel an order, connect to a
broker or exchange with credentials, move funds, or change a bot's risk
policy. It reads the status files the bots write, and reports what they say -
including when they say nothing.

    registry     which bots exist on this machine and where their files are
    contract     the normalised snapshot every adapter produces
    adapters     one explicit translator per bot export format
    ingest       reading files safely, freshness, durable storage
    performance  per-bot and combined results that can be reconciled
"""
