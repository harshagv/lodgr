"""Dates of a register that look wrong (ISS-0145: app.returns.register_dates), and which lines a GSTR-3B names for them. The
contract is tests/scenarios/in/test_register_dates_in.py; this is what is behind it: the border of every rule, on dates alone, and
the registers of a draft, of which each is read once and looked at by itself."""

from __future__ import annotations

import re
import time
from collections import Counter
from datetime import date
from typing import Any

import pytest
from test_gstr3b import ALL, BAD_BOOKS, BAD_SALES, Stub, draft, flagged, statement, stored
from test_register_totals import BOOKS, FIRST, SALES, both, register, row

from app.config import Settings
from app.returns.content import DocumentLine, FlagCode
from app.returns.red_flags import dates_look_wrong
from app.returns.register_dates import after_the_12th, brought_in, look_exchanged, of_another_year
from app.returns.sales_registers import MOST_REGISTERS

AUGUST, SEPTEMBER = (date(2026, 8, 1), date(2026, 8, 31)), (date(2026, 9, 1), date(2026, 9, 30))
JULY_TO_SEPTEMBER = (date(2026, 7, 1), date(2026, 9, 30))


def days(text: str) -> list[date]:
    """DD-MM of 2026 or DD-MM-YYYY, each of them: 13..16-09 is the 13th to the 16th."""
    found = []
    for first, last, month, year in re.findall(r"(\d\d)(?:\.\.(\d\d))?-(\d\d)(?:-(\d{4}))?", text):
        found += [
            date(int(year or 2026), int(month), day) for day in range(int(first), int(last or first) + 1)
        ]
    return found


# -- day and month (rule 1) ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dates", "exchanged"),
    [
        # 1a: 5 September, exchanged, is 9 May. More than three times as many as May has, as April and as June.
        ("09-05", False),
        ("09-05 13-09", True),
        ("09-05 13..15-09 20-05", False),
        ("09-05 13..16-09 20-05", True),
        ("09-05 13..15-09 20-04", False),
        ("09-05 13..16-09 20-04", True),
        ("09-05 13..15-09 20-06", False),
        ("09-05 13..16-09 20-06", True),
        # As each of the three, not as all together: six are not more than three times two.
        ("09-05 13..18-09 20-04 20..21-06", False),
        ("09-05 13..19-09 20-04 20..21-06", True),
        # What is next to the month that it would be in does not count, nor do dates up to the 12th.
        ("09-05 13-09 13..20-08 13..20-10", True),
        ("09-05 01..12-09 13-09 20-05", False),
        # December is next to January. 1 December, exchanged, is 12 January.
        ("12-01 13..15-12", True),
        ("12-01 13..15-12 20-12-2025", False),
        ("12-01 13..16-12 20-12-2025", True),
        # Against it: 5 September as it is, with more than three times as many as May, April and June. One for it is 9 February.
        ("09-02 13..15-09", True),
        ("09-02 05-09 13..15-09", False),
        ("09-02 05-09 13..15-09 20-05", True),
        ("09-02 05-09 13..16-09 20-05", False),
        ("09-02 05-09 13..15-09 20-04", True),
        ("09-02 05-09 13..16-09 20-06", False),
        ("09-02 09-03 05-09 13..15-09", True),  # two for it and one against it
        # These read one way only.
        ("09-09 13-09 13-05", False),
    ],
)
def test_when_day_and_month_look_exchanged(dates: str, exchanged: bool) -> None:
    for period in (SEPTEMBER, AUGUST, (date(2026, 1, 1), date(2026, 12, 31))):
        assert look_exchanged(set(days(dates)), period) is exchanged


def test_all_dates_decide_or_those_that_the_exchange_moves() -> None:
    """1b. First, 9 May and 5 September are even for September, and 10 February shows it for the whole file. Then a register from
    April on, of which two dates in April speak against it and only 9 January is of September."""
    whole = set(days("13..16-09 13..16-10 09-05 05-09 10-02"))
    assert look_exchanged(whole, SEPTEMBER)
    assert not look_exchanged(whole - set(days("10-02")), SEPTEMBER)
    last_month = set(days("13..16-04 01..02-04 13..16-09 09-01"))
    assert look_exchanged(last_month, SEPTEMBER)
    assert not look_exchanged(last_month, AUGUST)


def test_others_count_only_for_a_register_without_a_date_after_the_12th() -> None:
    others = after_the_12th(days("13..16-09 01..12-05"))
    assert look_exchanged(set(days("09-05")), SEPTEMBER, others)
    assert not look_exchanged(set(days("09-05 20-05")), SEPTEMBER, others)
    assert not look_exchanged(set(days("09-05")), SEPTEMBER, after_the_12th(days("01..12-09")))
    assert not look_exchanged(set(), SEPTEMBER, others)


@pytest.mark.parametrize(
    ("dates", "others"),
    [
        ("20-08 24-08 08-05 09-03", "03-09"),  # 5 August too, but it has dates in August
        ("20-08 24-08 05-08 09-08", ""),
        ("08-05 09-03", ""),  # nothing shows it
        # In September nothing speaks for it. From July to September does 12 July, which would leave it; 2 December is against it.
        ("09-03 12-07 02-12 21-12", "03-09"),
    ],
)
def test_what_the_exchange_brings_into_a_month_that_the_register_has_nothing_of(
    dates: str, others: str
) -> None:
    """Rule 8: of a file that comes after the draft nobody knows yet for which return it is, a month's or a quarter's."""
    assert brought_in(set(days(dates))) == set(days(others))


# -- the year (rule 2) -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dates", "period", "sales", "purchases"),
    [
        ("05-09 06-09 05-09-2027", SEPTEMBER, "05-09-2027", "05-09-2027"),
        ("05-09 06-09 05-09-2025", SEPTEMBER, "05-09-2025", ""),  # a bill can come late
        ("05-09 05-09-2027", SEPTEMBER, "", ""),  # one is not more than one
        ("05-09 06-09 05-09-2027", AUGUST, "", ""),  # in no return of August either way
        # It leaves the return of its own month too: with more of them in an earlier year, or in a later one.
        ("05-09 05-09-2025 06-09-2025", SEPTEMBER, "05-09", "05-09"),
        ("05-09 05-09-2027 06-09-2027", SEPTEMBER, "05-09", ""),
        ("05-09 05..06-09-2024 05..06-09-2027", SEPTEMBER, "05-09", "05-09"),
        # Nothing in the month before its own and in the one after, over the end of the year too.
        ("05-09 06-09 05-09-2027 31-08-2027", SEPTEMBER, "", ""),
        ("05-09 06-09 05-09-2027 01-10-2027", SEPTEMBER, "", ""),
        ("05-09 06-09 05-09-2027 31-07-2027 01-11-2027", SEPTEMBER, "05-09-2027", "05-09-2027"),
        ("05..06-01 05-01-2027 31-12", (date(2026, 1, 1), date(2026, 1, 31)), "", ""),
        # 29 February of a leap year, where the other one has 28 days.
        ("01..02-02-2027 29-02-2028", (date(2027, 2, 1), date(2027, 2, 28)), "29-02-2028", "29-02-2028"),
        ("01..02-02-2027 29-02-2028", (date(2028, 2, 1), date(2028, 2, 29)), "29-02-2028", "29-02-2028"),
    ],
)
def test_when_the_year_looks_wrong(dates: str, period: tuple[date, date], sales: str, purchases: str) -> None:
    for kind, named in ((False, sales), (True, purchases)):
        assert of_another_year(set(days(dates)), period, purchases=kind) == set(days(named))


def test_a_file_with_very_many_years_takes_no_time() -> None:
    """September of 5,000 years. To try each of them for every date would take minutes."""
    dates = {date(year, 9, day) for year in range(1, 5001) for day in range(1, 31)}
    start = time.process_time()
    assert of_another_year(dates, SEPTEMBER, purchases=False) == set()
    assert time.process_time() - start < 10


# -- which lines of which registers (rules 1c and 3) -----------------------------------------------


def file(kind: str, dates: str) -> bytes:
    """A register with one line for each of these days: the first is line 2."""
    return register(
        kind, *(row("70800.00", number=f"N/{n}", when=f"{day:%d-%m-%Y}") for n, day in enumerate(days(dates)))
    )


def named(settings: Settings, docs: list[Any], **how: Any) -> dict[str, list[str]]:
    """The lines that the flag names in the draft of ``docs``, by figure."""
    return flagged(draft(settings, docs, **how)[1], FlagCode.DATES_LOOK_WRONG)


TURNED = "09-02 09-03 20-08 13..30-09 08-09 09-09"  # 2 and 3 September; line 23 is 9 August, and line 24 one way only


@both
def test_a_line_is_named_if_it_would_come_into_the_period_or_leave_it(settings: Settings, kind: str) -> None:
    """Of July to September 9 August is there either way, and it is in no return of September."""
    others = [doc for doc in ALL if doc[0].doc_type != kind]
    docs = [*others, stored("r", kind, file(kind, TURNED))]
    for (start, end), lines in ((SEPTEMBER, (2, 3, 23)), (JULY_TO_SEPTEMBER, (2, 3)), (AUGUST, (23,))):
        assert named(settings, docs, start=start, end=end) == {FIRST[kind]: [f"r@line:{n}" for n in lines]}


WHOLE = "01..30-09"  # a shop that is open every day
SMALL = "09-02 09-03"  # two sales of its own in September, exchanged: the dates do not show it, but other registers do


@both
def test_each_register_is_looked_at_by_itself_and_a_small_one_beside_the_others(
    settings: Settings, kind: str
) -> None:
    """In whatever order they came, and not beside a register of the other table, though that has the whole month."""
    other = BOOKS if kind == SALES else SALES
    beside = stored("other", other, file(other, WHOLE))
    right, turned, small = (
        stored(name, kind, file(kind, dates))
        for name, dates in (("right", WHOLE), ("turned", TURNED), ("small", SMALL))
    )
    assert named(settings, [beside, small]) == named(settings, [beside, right]) == {}
    for docs in ([small, right], [right, small]):
        assert named(settings, docs) == {FIRST[kind]: ["small@line:2", "small@line:3"]}
    assert named(settings, [right, turned]) == {FIRST[kind]: [f"turned@line:{n}" for n in (2, 3, 23)]}


def test_a_line_of_the_year_before_is_named_of_sales_only(settings: Settings) -> None:
    """A bill can come a year late."""
    docs = [stored(kind, kind, file(kind, f"{WHOLE} 05-09-2025")) for kind in (SALES, BOOKS)]
    assert named(settings, docs) == {FIRST[SALES]: [f"{SALES}@line:32"]}


@both
def test_a_day_on_several_of_the_others_counts_once(settings: Settings, kind: str) -> None:
    """Two shops that are open on the same three days of September, and one sale in May: three are not more than three times one."""
    for shops, lines in (("13..15-09", {}), ("13..16-09", {FIRST[kind]: ["small@line:2"]})):
        docs = [
            stored("small", kind, file(kind, "09-05")),
            stored("one", kind, file(kind, shops)),
            stored("two", kind, file(kind, shops) + b"\n"),
            stored("may", kind, file(kind, "20-05")),
        ]
        assert named(settings, docs) == lines


@both
def test_a_file_that_was_uploaded_twice_is_looked_at_once(settings: Settings, kind: str) -> None:
    """Also one of cash sales, which is read again, as it may count twice (ISS-0105)."""
    raw = file(kind, TURNED)
    if kind == SALES:
        raw = re.sub(rb",N/\d+,", b",,", raw)
    others = [doc for doc in ALL if doc[0].doc_type != kind]
    found = named(settings, [*others, stored("one", kind, raw), stored("two", kind, raw)])
    assert found == {FIRST[kind]: ["one@line:2", "one@line:3", "one@line:23"]}


@pytest.mark.parametrize(
    ("why", "empty"),
    [
        ("no-gstr2b", [BOOKS]),
        ("no-gstin", [BOOKS]),
        ("too-many", [SALES]),
        ("no-rule", [SALES, BOOKS]),
        ("not-read", [SALES, BOOKS]),
    ],
)
def test_a_table_without_a_figure_has_the_flag_too_and_every_register_is_read_once(
    settings: Settings, why: str, empty: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Somebody will enter the amounts by hand then, and from the same registers."""
    docs = [stored(name, kind, file(kind, TURNED)) for name, kind in (("s", SALES), ("p", BOOKS))]
    how: dict[str, Any] = {}
    if why == "no-gstin":
        how = {"gstin": None}
    if why == "no-rule":
        docs = [(doc, raw.replace(b"-2026", b"-2025")) for doc, raw in docs if raw is not None]
        how = {"start": date(2025, 9, 1), "end": date(2025, 9, 30)}
    if why == "not-read":
        docs = [stored("s0", SALES, BAD_SALES), stored("p0", BOOKS, BAD_BOOKS), *docs]
    if why == "too-many":
        docs += [
            stored(f"s{n}", SALES, file(SALES, f"{13 + n % 18}-09") + b"\n" * n)
            for n in range(MOST_REGISTERS)
        ]
    if why != "no-gstr2b":
        docs.append(stored("g", "gstr2b", statement()))
    read: Counter[str] = Counter()
    content = Stub.document_content

    def counted(self: Stub, client_id: str, document_id: str) -> bytes | None:
        read[document_id] += 1
        return content(self, client_id, document_id)

    monkeypatch.setattr(Stub, "document_content", counted)
    _, figs = draft(settings, docs, **how)
    assert all(figs[FIRST[kind]].amount is None for kind in empty)
    assert flagged(figs, FlagCode.DATES_LOOK_WRONG) == {
        FIRST[kind]: [f"{name}@line:{n}" for n in (2, 3, 23)] for name, kind in (("s", SALES), ("p", BOOKS))
    }
    assert {d: n for d, n in read.items() if d != "g"} == {doc.id: 1 for doc, _ in docs if doc.id != "g"}


# -- what the flag says ----------------------------------------------------------------------------


@both
@pytest.mark.parametrize(
    ("dates", "year", "exchanged", "wrong_year", "lines"),
    [
        (TURNED, 2026, True, False, 3),
        (f"{WHOLE} 05-09-2027", 2026, False, True, 1),
        (f"{TURNED} 05-09-2027", 2026, True, True, 4),
        # One line for both: it is 9 May beside four days of May, and among two of September 2026.
        ("05-09-2027 13..16-05-2027 13..14-09", 2027, True, True, 1),
    ],
)
def test_the_flag_says_what_looks_wrong_and_counts_each_line_once(
    settings: Settings, kind: str, dates: str, year: int, exchanged: bool, wrong_year: bool, lines: int
) -> None:
    others = [doc for doc in ALL if doc[0].doc_type != kind]
    docs = [*others, stored("r", kind, file(kind, dates))]
    _, figs = draft(settings, docs, start=date(year, 9, 1), end=date(year, 9, 30))
    (flag,) = (x for x in figs[FIRST[kind]].flags if x.code is FlagCode.DATES_LOOK_WRONG)
    assert len(flag.lineage) == lines and re.findall(r"\d+", flag.message) == [str(lines)]
    assert ("day and month" in flag.message, "year" in flag.message) == (exchanged, wrong_year)


def test_the_flag_can_be_stored_however_many_lines_it_has_and_says_what_to_do() -> None:
    lines = [DocumentLine(document_id="d", locator=f"line:{n}") for n in range(2, 1_000_002)]
    both_ways = dates_look_wrong(lines, lines[-3:])
    assert (both_ways.code, both_ways.lineage) == (FlagCode.DATES_LOOK_WRONG, tuple(lines))
    assert re.findall(r"\d+", both_ways.message) == ["1000000"]
    for flag in (both_ways, dates_look_wrong(lines[:1], []), dates_look_wrong([], lines[:1])):
        for words in (
            "With the other date they would enter or leave this return. Check the dates in the file.",
            "upload a corrected file first, then withdraw the old one.",
            "Withdraw it only if all on it that is right is also on a register that stays.",
            "none of it counts, in any month. Then draft again.",
        ):
            assert words in flag.message
