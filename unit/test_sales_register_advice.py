"""What a firm is told of its sales registers, done to its end (ISS-0105: FIX, NOTES and remark of
app/returns/sales_registers.py, and README).

A firm that withdraws a register whose sales are on no other gets a tax that is too low, and nothing says so. So each advice
is followed here, and Table 3.1 is compared with the sales there were, which only this file knows; and no text tells a firm
to do anything that is not followed here. Whoever changes an advice changes it here too, with a firm that follows it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from test_gstr3b import amounts, draft, register

from app.config import Settings
from app.returns.sales_registers import FIX, MOST_REGISTERS, NOTES, CombinedRegisters, Finding, remark

A, B = "29ZZZCS1001A1ZG", "29ZZZCM2002B1ZH"

# The advice of the texts: when, and what to do then.
type Advice = tuple[str, str]
ONE_REGISTER = (
    "upload one register that has each sale of these registers once, and then withdraw those it replaces: all lines of one "
    "register are counted."
)
PART = (
    "one is the whole month and the other a part of it",
    "withdraw the part if all its sales are on the whole, or upload the other parts. Never withdraw the whole while a part "
    "is missing.",
)
ON_ONE_THAT_STAYS = (
    "all sales of a register are on one that stays",
    "withdraw it. That is so for a copy, for every part of the month beside the whole, and for the bills of a shop beside "
    "the books that have their total: withdraw the bills, not the books.",
)
OLDER = ("documents were added or cancelled since", "withdraw the older register.")
BY_MISTAKE = ("documents in common are on one of them by mistake", "take them out of that one.")
STAY = "take them out of one of the two, so that they stay on the other."
OVERLAP = ("two parts of the month overlap", STAY)
SOME = ("only some sales of a register are on another one too", STAY)
DIFFERENT = ("these are different sales", ONE_REGISTER)
ONE_NUMBER = ("a document in common is two different sales", ONE_REGISTER)
NUMBERS = (
    "the numbers belong to different sales",
    f"correct the wrong one, {ONE_REGISTER}",
)
WRONG = (
    "",
    "Check the document: every register that is wrong or out of date has to be corrected or withdrawn.",
)
ADVICE: dict[Finding, tuple[Advice, ...]] = {
    "repeated_documents": (DIFFERENT,),
    "number_written_differently": (NUMBERS,),
    "document_differs": (WRONG, DIFFERENT),
    "not_on_every_register": (PART, OLDER, BY_MISTAKE, OVERLAP, ONE_NUMBER),
    "perhaps_one_sale": (ON_ONE_THAT_STAYS, SOME, DIFFERENT),
}
TOO_MANY = (
    f"there are more than {MOST_REGISTERS}",
    "first upload registers that have the sales of several of these, each sale once, and then withdraw those they replace; or "
    "withdraw those that are not needed.",
)
IN_README = (PART, ON_ONE_THAT_STAYS, OLDER, SOME, DIFFERENT, TOO_MANY)
# Stands in every text, whatever the reason: a corrected register comes first, and only then the old one goes.
WITHDRAWING = (
    "A partner or manager can withdraw a register, with a reason. Once a register is withdrawn, none of its sales count, in "
    "any month. So withdraw one only if every sale on it that is right is also on a register that stays. If not, correct it "
    "and upload it again first, and then withdraw the old one."
)


def sentence(advice: Advice) -> str:
    when, what = advice
    return f"If {when}, {what}" if when else what


def bullet(advice: Advice) -> str:
    when, what = advice
    return f"- **{when[0].upper()}{when[1:]}:** {what}"


# -- Firms that do it ----------------------------------------------------------------------------------


def sale(number: str, day: int, taxable: int, customer: str = A, month: int = 9) -> str:
    """The line of an invoice within the State, at 18%."""
    t, tax = Decimal(taxable), Decimal(taxable) * 9 / 100
    amount = f"{t:.2f},0.00,{tax:.2f},{tax:.2f},0.00,{t + 2 * tax:.2f}"
    return f"{customer},ZZZ Buyer,Invoice,{number},{day:02d}-{month:02d}-2026,29,Taxable,{amount}"


def bill(number: str, day: int, taxable: int, month: int = 9) -> str:
    """One to a consumer."""
    return sale(number, day, taxable, "", month)


type Sales = list[str]


@dataclass(frozen=True)
class Follows:
    """A firm with these registers, whose draft has ``finding``. It uploads what is new, and then withdraws the old."""

    finding: Finding
    advice: Advice
    registers: dict[str, Sales]
    sold: Sales  # each sale there was, once
    withdraws: tuple[str, ...] = ()
    uploads: dict[str, Sales] = field(default_factory=dict)


# Two shops: two invoices each, and the cash sales in one line.
H = [sale("H/1", 2, 60000), sale("H/2", 9, 40000, B), bill("H/CASH", 30, 20000)]
P = [sale("P/1", 5, 15000), sale("P/2", 12, 25000, B), bill("P/CASH", 30, 30000)]
TILL = [bill(f"{n:04d}", 4 * n, 100 * n) for n in range(1, 8)]
SAME_BILLS = [bill(str(n), 4 * n, 100 * n) for n in range(1, 8)]  # of seven days
SECOND, THIRD = (
    [bill(f"S-{n}", 3 * n, 50 * n + 20) for n in range(1, 9)],
    [bill(f"T-{n}", 3 * n + 1, 75 * n) for n in range(1, 10)],
)
# The books of these shops have two invoices, and the bills of a till in one line: 2,800.00, 1,960.00 and 3,375.00.
BOOKS, BOOKS_OF_THREE = [*P[:2], bill("CASH", 30, 2800)], [*P[:2], bill("CASH", 30, 8135)]
AS_MUCH = [*(bill(f"F-{n}", 3 * n, 100 * n + 200) for n in range(1, 8)), bill("F-8", 25, 560)]  # 4,760.00
# The two shops' quarter. H/9 was 70,000.00 and is 71,000.00 now.
JULY_H, JULY_P = [sale("H/7", 5, 40000, month=7)], [sale("P/7", 8, 31000, month=7)]
QUARTER_H, QUARTER_P = [*JULY_H, H[0], sale("H/9", 9, 70000, B)], [*JULY_P, *P]
CORRECTED_H = [H[0], sale("H/9", 9, 71000, B)]

FIRMS = {
    "the part of a month goes": Follows(
        "not_on_every_register", PART, {"h": H, "month": [*H, *P]}, [*H, *P], withdraws=("h",)
    ),
    "the other part of the month comes": Follows(
        "not_on_every_register", PART, {"h": H, "month": [*H, *P]}, [*H, *P], uploads={"p": P}
    ),
    "a part has another month too, so the other part comes": Follows(
        "not_on_every_register",
        PART,
        {"h": [*JULY_H, *H], "month": [*H, *P], "july": JULY_P},
        [*JULY_H, *JULY_P, *H, *P],
        uploads={"p": P},
    ),
    "a list of cash sales proves nothing, so every part goes": Follows(
        "perhaps_one_sale", ON_ONE_THAT_STAYS, {"b2b": H[:2], "month": H, "b2c": H[2:]}, H, ("b2b", "b2c")
    ),
    "a copy without the first zeros goes": Follows(
        "perhaps_one_sale",
        ON_ONE_THAT_STAYS,
        {"till": TILL, "sheet": [x.replace(",Invoice,000", ",Invoice,") for x in TILL]},
        TILL,
        withdraws=("sheet",),
    ),
    "the export from before the last sale goes": Follows(
        "not_on_every_register", OLDER, {"old": H[:2], "new": H}, H, withdraws=("old",)
    ),
    "the export from before a cancellation goes": Follows(
        "not_on_every_register", OLDER, {"old": H, "new": H[1:]}, H[1:], withdraws=("old",)
    ),
    "a sale of the one shop was booked in the other too": Follows(
        "not_on_every_register",
        BY_MISTAKE,
        {"h": H, "p": [*P, H[0]]},
        [*H, *P],
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
    "two parts of the month have the 9th, and it stays on the first": Follows(
        "not_on_every_register",
        OVERLAP,
        {"to the 9th": H[:2], "from the 9th": H[1:]},
        H,
        uploads={"from the 10th": H[2:]},
        withdraws=("from the 9th",),
    ),
    "two parts of the month have the 9th, and it stays on the second": Follows(
        "not_on_every_register",
        OVERLAP,
        {"to the 9th": H[:2], "from the 9th": H[1:]},
        H,
        uploads={"to the 8th": H[:1]},
        withdraws=("to the 9th",),
    ),
    "H/9a and H/9A are two sales": Follows(
        "not_on_every_register",
        ONE_NUMBER,
        {"h": [sale("H/9a", 3, 5000), H[0]], "p": [sale("H/9A", 3, 5000), P[0]]},
        [sale("H/9a", 3, 5000), H[0], sale("H/9A", 3, 5000), P[0]],
        uploads={"both": [sale("H/9a", 3, 5000), H[0], sale("H/9A", 3, 5000), P[0]]},
        withdraws=("h", "p"),
    ),
    "P/1 was given the number H/1": Follows(
        "document_differs",
        WRONG,
        {"h": H, "p": [P[0].replace("P/1", "H/1"), *P[1:]]},
        [*H, *P],
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
    "a copy has a wrong amount": Follows(
        "document_differs", WRONG, {"h": H, "copy": [sale("H/1", 2, 6000), *H[1:]]}, H, withdraws=("copy",)
    ),
    "each of two copies has a wrong amount": Follows(
        "document_differs",
        WRONG,
        {"one": [sale("H/1", 2, 6000), *H[1:]], "two": [H[0], sale("H/2", 9, 4000, B), H[2]]},
        H,
        uploads={"corrected": H},
        withdraws=("one", "two"),
    ),
    "a quarter is out of date, and July is on no other": Follows(
        "document_differs",
        WRONG,
        {"h": QUARTER_H, "p": QUARTER_P, "h, September": CORRECTED_H},
        [*JULY_H, *CORRECTED_H, *QUARTER_P],
        uploads={"h, corrected": [*JULY_H, *CORRECTED_H]},
        withdraws=("h",),
    ),
    "both shops have one line CASH": Follows(
        "document_differs",
        DIFFERENT,
        {"h": [*H[:2], bill("CASH", 30, 20000)], "p": [*P[:2], bill("CASH", 30, 30000)]},
        [*H, *P],
        uploads={"both": [*H, *P]},
        withdraws=("h", "p"),
    ),
    "a sale of the one shop is on the other under another number": Follows(
        "perhaps_one_sale",
        SOME,
        {"h": H, "p": [*P, H[0].replace("H/1", "P/3")]},
        [*H, *P],
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
    "the bills of a shop go, and the books with their total stay": Follows(
        "perhaps_one_sale", ON_ONE_THAT_STAYS, {"till": TILL, "books": BOOKS}, BOOKS, withdraws=("till",)
    ),
    "the books have one line for the bills of three shops": Follows(
        "perhaps_one_sale",
        ON_ONE_THAT_STAYS,
        {"one": TILL, "two": SECOND, "books": BOOKS_OF_THREE, "three": THIRD},
        BOOKS_OF_THREE,
        withdraws=("one", "two", "three"),
    ),
    "an invoice on the till is not in the books": Follows(
        "perhaps_one_sale",
        SOME,
        {"till": [*TILL, H[0]], "books": BOOKS},
        [H[0], *BOOKS],
        uploads={"till, corrected": [H[0]]},
        withdraws=("till",),
    ),
    "one shop sold as much as two others together": Follows(
        "perhaps_one_sale",
        DIFFERENT,
        {"one": TILL, "two": SECOND, "three": AS_MUCH},
        [*TILL, *SECOND, *AS_MUCH],
        uploads={"all": [*TILL, *SECOND, *AS_MUCH]},
        withdraws=("one", "two", "three"),
    ),
    "0001 and 1 are bills of two shops": Follows(
        "perhaps_one_sale",
        DIFFERENT,
        {"h": [*H, TILL[0]], "p": [*P, bill("1", 8, 1700)]},
        [*H, TILL[0], *P, bill("1", 8, 1700)],
        uploads={"both": [*H, TILL[0], *P, bill("1", 8, 1700)]},
        withdraws=("h", "p"),
    ),
    "two shops are alike in every bill": Follows(
        "repeated_documents",
        DIFFERENT,
        {"one": SAME_BILLS, "other": SAME_BILLS[::-1]},
        [*SAME_BILLS, *SAME_BILLS],
        uploads={"both": [*SAME_BILLS, *SAME_BILLS]},
        withdraws=("one", "other"),
    ),
    "H/9a and H/9A are two sales, and the other sales are on both": Follows(
        "number_written_differently",
        NUMBERS,
        {"one": [*H, sale("H/9a", 3, 5000)], "other": [*H, sale("H/9A", 3, 5000)]},
        [*H, sale("H/9a", 3, 5000), sale("H/9A", 3, 5000)],
        uploads={"both": [*H, sale("H/9a", 3, 5000), sale("H/10", 3, 5000)]},
        withdraws=("one", "other"),
    ),
}


def table_3_1(settings: Settings, registers: dict[str, Sales], month: int) -> list[str | None]:
    days = date(2026, month, 1), date(2026, month, 31 if month == 7 else 30)
    return amounts(
        draft(settings, [register(name, *rows) for name, rows in registers.items()], *days)[1], "3.1(a)"
    )


def right(sold: Sales, month: int) -> list[str]:
    lines = [line.split(",") for line in sold if f"-{month:02d}-2026" in line]
    return [f"{sum((Decimal(line[n]) for line in lines), Decimal()):.2f}" for n in range(7, 12)]


@pytest.mark.parametrize("firm", FIRMS.values(), ids=FIRMS)
def test_a_firm_that_does_what_it_is_told_gets_the_sales_there_were(
    settings: Settings, firm: Follows
) -> None:
    result, _ = draft(settings, [register(name, *rows) for name, rows in firm.registers.items()])
    told = next(f["suggested_fix"] for f in result.register_findings if f["finding"] == firm.finding)
    assert sentence(firm.advice) in told and firm.advice in ADVICE[firm.finding]

    everything = firm.registers | firm.uploads
    kept = {name: rows for name, rows in everything.items() if name not in firm.withdraws}
    months = [7, 9] if any("-07-2026" in line for line in firm.sold) else [9]
    for month in months:
        assert table_3_1(settings, kept, month) == right(firm.sold, month)
        if firm.withdraws:  # until then there is no figure, or it is right already
            assert table_3_1(settings, everything, month) in ([None] * 5, right(firm.sold, month))
    if firm.uploads and firm.withdraws:  # and if they withdraw first, it is wrong or there is none
        at_once = {name: rows for name, rows in firm.registers.items() if name not in firm.withdraws}
        assert [table_3_1(settings, at_once, m) for m in months] != [right(firm.sold, m) for m in months]


def test_a_firm_with_too_many_registers_that_does_what_it_is_told_gets_the_sales_there_were(
    settings: Settings,
) -> None:
    """TOO_MANY, which no finding tells. The shops have as many registers as there may be, and a stall has one more. Its sale goes
    into one register with those of the last two shops, and then those three are withdrawn. Or there is a register of the last
    two shops beside theirs: it is not needed, or theirs are not."""
    sold = [sale(f"S{n}/1", n % 30 + 1, 100 * n + 70) for n in range(MOST_REGISTERS)]
    shops, stall = {f"S{n}": [line] for n, line in enumerate(sold)}, [sale("X/1", 30, 7000)]
    assert table_3_1(settings, shops, 9) == right(sold, 9)

    too_many, all_three = {**shops, "stall": stall}, {"all three": [*sold[-2:], *stall]}
    for registers in (too_many, too_many | all_three):  # until the three are withdrawn
        assert table_3_1(settings, registers, 9) == [None] * 5
    left = dict([*shops.items()][:-2])
    assert table_3_1(settings, left | all_three, 9) == right([*sold, *stall], 9)
    assert table_3_1(settings, left, 9) == right(sold[:-2], 9)  # withdrawn first: too low

    both = {"both": sold[-2:]}
    assert table_3_1(settings, shops | both, 9) == [None] * 5
    assert table_3_1(settings, left | both, 9) == right(
        sold, 9
    )  # and without it there are the shops' from above


def test_the_whole_month_is_never_withdrawn_while_a_part_is_missing(settings: Settings) -> None:
    """Why PART says so, and why it says "if" of the part: the tax is too low."""
    assert table_3_1(settings, {"h": H}, 9) == ["120000.00", "0.00", "10800.00", "10800.00", "0.00"]
    assert right([*H, *P], 9) == ["190000.00", "0.00", "17100.00", "17100.00", "0.00"]
    with_july = FIRMS["a part has another month too, so the other part comes"]
    without = {name: rows for name, rows in with_july.registers.items() if name != "h"}
    assert table_3_1(settings, without, 7) == right(JULY_P, 7) != right(with_july.sold, 7)


def test_a_sale_on_two_registers_is_not_taken_out_of_both(settings: Settings) -> None:
    """Why STAY says so: that a sale is on another register too is true of both, and without it the tax is too low."""
    assert table_3_1(settings, {"to the 8th": H[:1], "from the 10th": H[2:]}, 9) == right([H[0], H[2]], 9)
    for text in (FIX["not_on_every_register"], FIX["perhaps_one_sale"], words_of_the_readme()):
        assert "stay on the other" in text and "Take them out of it" not in text


# -- The texts --------------------------------------------------------------------------------------------


def words_of_the_readme() -> str:
    """What README says to do about registers that do not fit."""
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("**When Table 3.1 is empty for this**")[1]
    return " ".join(section.split("**What the files do not show.**")[0].split())


def says_only(text: str, known: list[str]) -> None:
    """Each of these once, and nothing else that a firm is to do."""
    for advice in known:
        assert text.count(advice) == 1, (advice, text)
        text = text.replace(advice, "")
    assert not re.search(r"(?i)\b(withdraw|upload|correct|take|remove|delete|drop|keep|leave)\b", text), text


@pytest.mark.parametrize("name", FIX)
def test_a_finding_and_its_note_advise_only_what_is_followed_here(name: Finding) -> None:
    for text in (FIX[name], *([NOTES[name]] if name in NOTES else [])):
        says_only(text, [*map(sentence, ADVICE[name]), WITHDRAWING])


def test_readme_and_the_summary_advise_only_what_is_followed_here() -> None:
    says_only(words_of_the_readme(), [*map(bullet, IN_README), WITHDRAWING])
    says_only(remark(CombinedRegisters(registers=3, concerned=(0, 2))), [WITHDRAWING])
    too_many = TOO_MANY[1].capitalize()
    says_only(remark(CombinedRegisters(registers=MOST_REGISTERS + 1)), [too_many, WITHDRAWING])


def test_every_advice_is_followed() -> None:
    followed = {(firm.finding, firm.advice) for firm in FIRMS.values()}
    assert followed == {(name, advice) for name, ways in ADVICE.items() for advice in ways}
    assert {TOO_MANY, *(advice for _, advice in followed)} >= set(IN_README)
