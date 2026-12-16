"""Resolve which heating block is active at a given local time.

A block runs from its ``start_local`` on each of its ``days`` until the next
block starts — which may be later the same day, the next morning, or (for a
sparse schedule) several days later. So "21:00 bedroom" followed by "07:00
downstairs" means bedroom is primary from 21:00 to 07:00 across midnight.

Pure functions; no I/O.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from app.config.schema import DAY_IDS, HeatingBlock


def _start_time(block: HeatingBlock) -> time:
    h, m = block.start_local.split(":")
    return time(int(h), int(m))


def _starts_on(blocks: list[HeatingBlock], day_offset: int, now_local: datetime):
    """Yield (start_datetime, block) for every block start on now+day_offset."""
    d = (now_local + timedelta(days=day_offset)).date()
    day_id = DAY_IDS[d.weekday()]
    for b in blocks:
        if day_id in b.days:
            yield datetime.combine(d, _start_time(b), tzinfo=now_local.tzinfo), b


def active_block(
    blocks: list[HeatingBlock], now_local: datetime
) -> tuple[HeatingBlock, datetime] | None:
    """The block in force at ``now_local`` and when it started.

    None only when there are no blocks at all (every block recurs weekly, so
    a 7-day look-back always finds one otherwise).
    """
    for offset in range(0, -8, -1):
        candidates = [(s, b) for s, b in _starts_on(blocks, offset, now_local) if s <= now_local]
        if candidates:
            start, block = max(candidates, key=lambda sb: sb[0])
            return block, start
    return None


def next_change(
    blocks: list[HeatingBlock], now_local: datetime
) -> tuple[HeatingBlock, datetime] | None:
    """The next block start strictly after ``now_local``."""
    for offset in range(0, 8):
        candidates = [(s, b) for s, b in _starts_on(blocks, offset, now_local) if s > now_local]
        if candidates:
            start, block = min(candidates, key=lambda sb: sb[0])
            return block, start
    return None
