"""Holiday calendars in the au pack (packs/au/calendars/), used by ``business_days_after_event``.

Sources: https://www.ato.gov.au/businesses-and-organisations/super-for-employers/paying-super-on-payday/payment-deadlines-for-payday-super
("Definition of 'business day'": not a Saturday, Sunday or a public holiday for the whole of any
Australian state or territory); packs/README.md ("Due keys"); CLAUDE.md non-negotiable 5 ("Unknown
means unknown ... never guess a value"). The per-state holiday sources are in each calendar's notes.
"""

from __future__ import annotations

import functools
from datetime import date, timedelta
from urllib.parse import urlsplit

import pytest

from app.rules_engine import HolidayCalendarGap, RulePack, load_pack
from tests.acceptance_support import ROOT

PAYDAY_SUPER = "au.super.payday.due"
STATES_AND_TERRITORIES = {"NSW", "VIC", "QLD", "WA", "SA", "TAS", "ACT", "NT"}
# The Payday Super worked examples in tests/rules/au/super.yaml run from 30 July to 21 December
# 2026; the calendars must cover at least the 2026-27 income year that contains them.
MUST_COVER = (date(2026, 7, 1), date(2027, 6, 30))


@functools.cache
def pack(jurisdiction: str) -> RulePack:
    return load_pack(ROOT / "packs", jurisdiction)


def covered_to(start: date) -> date:
    """Last day of the unbroken run of calendar coverage that begins on ``start``."""
    calendars = sorted(pack("au").calendars, key=lambda c: c.covers_from)
    day = start - timedelta(days=1)
    for cal in calendars:
        if cal.covers_from <= day + timedelta(days=1) <= cal.covers_to:
            day = cal.covers_to
    return day


def test_au_calendars_cite_official_sources() -> None:
    """Source: agents/team1.md "Rule verification" (official source, checked_on, excerpt under 40
    words; verified_on/verified_by only from a named human) applied to the holiday data, and the
    ATO page in the module docstring (holidays are those of Australian states and territories)."""
    calendars = pack("au").calendars
    assert calendars, "the au pack needs a holiday calendar under packs/au/calendars/"
    for cal in calendars:
        where = f"calendar from {cal.covers_from}"
        assert urlsplit(cal.source).netloc.endswith(".gov.au"), where
        assert cal.checked_on is not None, where
        assert cal.source_excerpt and len(cal.source_excerpt.split()) < 40, where
        assert cal.notes, f"{where}: notes must name each state/territory source"
        for day, holiday in cal.holidays.items():
            assert set(holiday.regions) <= STATES_AND_TERRITORIES, f"{where}: {day} {holiday.regions}"


def test_au_calendars_cover_payday_super_from_its_start() -> None:
    """Source: packs/README.md (business_days_after_event needs a holiday calendar) and the Payday
    Super rule's effective_from (1 July 2026, ATO page in the module docstring). Coverage must be
    unbroken from the first Payday Super day through 30 June 2027."""
    start = min(r.effective_from for r in pack("au").rules if r.id == PAYDAY_SUPER)
    assert start == MUST_COVER[0]
    assert covered_to(start) >= MUST_COVER[1]


def test_window_past_the_last_calendar_is_unknown_not_guessed() -> None:
    """Source: CLAUDE.md non-negotiable 5 ("Unknown means unknown"); packs/README.md ("a day
    outside every range is unknown"). A Payday Super window that runs past the last covered day must
    raise HolidayCalendarGap rather than assume the uncovered days are business days."""
    last = covered_to(MUST_COVER[0])
    with pytest.raises(HolidayCalendarGap):
        pack("au").obligation(PAYDAY_SUPER, event_date=last, production=False)
