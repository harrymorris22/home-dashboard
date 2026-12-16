from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.config.schema import HeatingBlock
from app.heating.schedule import active_block, next_change

LDN = ZoneInfo("Europe/London")
ALL = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _blk(start, sensors, days=ALL, target=20.0, label=""):
    return HeatingBlock(
        label=label, days=days, start_local=start, target_c=target, sensors=sensors
    )


DAY = _blk("07:00", ["downstairs"], label="Day")
NIGHT = _blk("21:00", ["bedroom"], label="Night", target=19.0)


def _at(mo, d, h, mi=0):
    return datetime(2026, mo, d, h, mi, tzinfo=LDN)


def test_no_blocks():
    assert active_block([], _at(12, 16, 12)) is None
    assert next_change([], _at(12, 16, 12)) is None


def test_night_block_runs_across_midnight():
    # 2026-12-16 is a Wednesday.
    blocks = [DAY, NIGHT]
    for h, mi in [(21, 0), (23, 59), (2, 0), (6, 59)]:
        day = 16 if h >= 21 else 17
        b, start = active_block(blocks, _at(12, day, h, mi))
        assert b.label == "Night", (h, mi)
        assert start == _at(12, 16, 21)
    b, _ = active_block(blocks, _at(12, 17, 7, 0))
    assert b.label == "Day"


def test_before_first_block_of_day_uses_previous_day():
    b, start = active_block([DAY, NIGHT], _at(12, 16, 3))
    assert b.label == "Night"
    assert start.day == 15


def test_day_filter_and_week_wrap():
    weekend = _blk("09:00", ["mezzanine"], days=["sat", "sun"], label="Weekend")
    weekday = _blk("06:30", ["downstairs"], days=["mon", "tue", "wed", "thu", "fri"], label="Weekday")
    blocks = [weekend, weekday]
    # Saturday 2026-12-19 08:00: Friday's 06:30 weekday block still running.
    b, start = active_block(blocks, _at(12, 19, 8))
    assert b.label == "Weekday" and start.day == 18
    # Saturday 10:00 → weekend.
    assert active_block(blocks, _at(12, 19, 10))[0].label == "Weekend"
    # Monday 2026-12-21 05:00 → Sunday's weekend block wraps into Monday.
    b, start = active_block(blocks, _at(12, 21, 5))
    assert b.label == "Weekend" and start.day == 20


def test_sparse_single_day_block_found_a_week_back():
    only_mon = _blk("08:00", ["bedroom"], days=["mon"], label="Mon")
    b, start = active_block([only_mon], _at(12, 20, 23))  # Sunday
    assert b.label == "Mon" and start.day == 14


def test_next_change():
    b, at = next_change([DAY, NIGHT], _at(12, 16, 12))
    assert b.label == "Night" and at == _at(12, 16, 21)
    b, at = next_change([DAY, NIGHT], _at(12, 16, 22))
    assert b.label == "Day" and at == _at(12, 17, 7)
    # Exactly at a start → that block is active, the next change is the other.
    b, at = next_change([DAY, NIGHT], _at(12, 16, 21))
    assert b.label == "Day"
