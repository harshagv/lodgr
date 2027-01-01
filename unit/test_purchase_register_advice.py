"""What a firm is told of its purchase registers, done to its end (ISS-0115: REGISTER_FIX, CREDIT_NOTE_FIX and, of a document in
another month, DATE_FIRST and its like of app/reconcile/gstr2b_itc.py, MATCH_NOTES of app/returns/gstr3b.py, and README).

As test_sales_register_advice.py: each advice is followed here, and Table 4(A)(5) is compared with the credit of the purchases
there were, which only this file knows; and no text tells a firm to do anything that is not followed here. Whoever changes an
advice changes it here too, with a firm that follows it. ``booked_in_another_month`` and ``reported_in_another_month`` ask for
another register if the books have a wrong date. What else they advise is followed in test_late_invoice.py.
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from test_gstr3b import PURCHASE_HEADER, amounts, draft, stored
from test_reconcile_gstr2b_itc import run
from test_sales_register_advice import Advice, bullet, says_only, sentence

from app.config import Settings
from app.reconcile.gstr2b_itc import (
    CLAIM,
    CREDIT_NOTE,
    CREDIT_NOTE_FIX,
    DATE_AND_AMOUNTS_FIRST,
    DATE_FIRST,
    DATES_FIRST,
    ONLY_BOOKED_FIX,
    OTHER_MONTH_AND_AMOUNTS_FIX,
    OTHER_MONTH_FIX,
    REGISTER_FIX,
    credit_note_summary,
)
from app.returns.gstr3b import MATCH_NOTES

A, B = "29ZZZCS1001A1ZG", "27ZZZCM2002B1ZL"

PART = (
    "one is the whole month and the other a part of it",
    "withdraw the part if all its purchases are on the whole, or upload the other parts. Never withdraw the whole while a "
    "part is missing.",
)
OLDER = ("documents were added or taken out since", "withdraw the older register.")
TWO_SETS = (
    "the same month is there in two sets of registers, say by branch and by half-month",
    "withdraw all of one set if all its purchases are on the other.",
)
BY_MISTAKE = ("documents in common are on one of them by mistake", "take them out of that one.")
OVERLAP = (
    "two parts of the month overlap",
    "take them out of one of the two, so that they stay on the other.",
)
WRONG = (
    "",
    "Check the supplier's document: every register that is wrong or out of date has to be corrected or withdrawn. All lines "
    "of a document have to be on one register.",
)
NUMBERS = (
    "the numbers really belong to two documents",
    "correct the wrong one in the books and upload the register again.",
)
WRONG_ON_ALL = ("a purchase on them is wrong", "correct it in the books and upload the register again.")
NOT_BOOKED = (
    "it is reported right",
    "book it as reported (supplier GSTIN, number, date and amounts) and upload the register again. The old one does not fit "
    "with the new one, so it has to be withdrawn.",
)
DATE = ("the books have another, say the day of booking", "correct it and upload the register again.")
DATE_AND_AMOUNTS = ("the books have others", "correct them and upload the register again.")
# What each text advises, by the code of the finding, or by the reason why there is no figure. Of documents in another month: if the
# right date can bring the credit, and else nothing.
ADVICE: dict[str, tuple[Advice, ...]] = {
    "repeated_documents": (),
    "number_written_differently": (NUMBERS,),
    "booked_in_another_month": (DATE,),
    "reported_in_another_month": (DATE,),
    "an entry": (DATE, DATE_AND_AMOUNTS),
    "document_differs": (WRONG,),
    "not_on_every_register": (PART, OLDER, TWO_SETS, BY_MISTAKE, OVERLAP),
    "credit_note": (NOT_BOOKED,),
}
IN_A_NOTE: dict[str, tuple[Advice, ...]] = {
    "repeated_documents": (WRONG_ON_ALL,),
    "number_written_differently": (NUMBERS,),
    "booked_in_another_month": (DATE,),
    "reported_in_another_month": (DATE,),
}
IN_README = ADVICE["not_on_every_register"]
WITHDRAWING = (
    "A partner or manager can withdraw a register, with a reason. Once a register is withdrawn, none of its purchases count, "
    "in any month. So withdraw one only if every purchase on it that is right is also on a register that stays. If not, "
    "correct it and upload it again first, and then withdraw the old one."
)


# -- Firms that do it ----------------------------------------------------------------------------------


def bought(
    number: str, day: int, taxable: int, supplier: str = A, month: int = 9, kind: str = "Invoice"
) -> str:
    """The register's row of a purchase within the State, at 18%."""
    t, tax = Decimal(taxable), Decimal(taxable) * 9 / 100
    amount = f"{t:.2f},0.00,{tax:.2f},{tax:.2f},0.00,{t + 2 * tax:.2f}"
    return f"{supplier},ZZZ Seller,{kind},{number},{day:02d}-{month:02d}-2026,29,{amount}"


type Purchases = list[str]


@dataclass(frozen=True)
class Follows:
    """A firm with these registers, of which Lodgr says ``finding``. It uploads what is new, and then withdraws the old."""

    finding: str
    advice: Advice
    registers: dict[str, Purchases]
    bought: Purchases  # each purchase there was, once, as its supplier reported it
    withdraws: tuple[str, ...] = ()
    uploads: dict[str, Purchases] = field(default_factory=dict)


# Two branches, and a supplier's credit note to one of them.
H = [bought("H/1", 2, 60000), bought("H/2", 9, 40000, B), bought("H/3", 30, 20000)]
P = [bought("P/1", 5, 15000), bought("P/2", 12, 25000, B), bought("P/C1", 28, 5000, kind="Credit Note")]
# Their quarter. H/9 was 70,000.00 and is 71,000.00 now.
JULY_H, JULY_P = [bought("H/7", 5, 40000, month=7)], [bought("P/7", 8, 31000, month=7)]
QUARTER_H, QUARTER_P = [*JULY_H, H[0], bought("H/9", 9, 70000, B)], [*JULY_P, *P]
CORRECTED_H = [H[0], bought("H/9", 9, 71000, B)]
WRONG_H = [bought("H/1", 2, 6000), *H[1:]]
# P/7 of 8 July, which its supplier reported in July, booked in September.
BOOKED_LATE, AND_WRONG = [bought("P/7", 3, 31000)], [bought("P/7", 3, 13000)]
# P/2 of 12 September, which its supplier reported in September, with the date of 12 August in the books.
WRONG_MONTH = [P[0], bought("P/2", 12, 25000, B, month=8), P[2]]
WRONG_MONTH_AND_AMOUNT = [P[0], bought("P/2", 12, 2500, B, month=8), P[2]]
BY_BRANCH_AND_HALF = {"h": H, "p": P, "to the 15th": [*H[:2], *P[:2]], "from the 16th": [H[2], P[2]]}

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
    "the export from before the last purchase goes": Follows(
        "not_on_every_register", OLDER, {"old": H[:2], "new": H}, H, withdraws=("old",)
    ),
    "the export from before a purchase was taken out goes": Follows(
        "not_on_every_register", OLDER, {"new": H[1:], "old": H}, H[1:], withdraws=("old",)
    ),
    "the branches go, and the two halves of the month stay": Follows(
        "not_on_every_register", TWO_SETS, BY_BRANCH_AND_HALF, [*H, *P], withdraws=("h", "p")
    ),
    "the halves go, and the branches stay": Follows(
        "not_on_every_register",
        TWO_SETS,
        BY_BRANCH_AND_HALF,
        [*H, *P],
        withdraws=("to the 15th", "from the 16th"),
    ),
    "a purchase of the one branch was booked in the other too": Follows(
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
    "P/1 was given the number H/1": Follows(
        "document_differs",
        WRONG,
        {"h": H, "p": [P[0].replace("P/1", "H/1"), *P[1:]]},
        [*H, *P],
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
    "each of two branches has one of the two lines of P/1": Follows(
        "document_differs",
        WRONG,
        {"h": [*H, bought("P/1", 5, 5000)], "p": [bought("P/1", 5, 10000), *P[1:]]},
        [*H, *P],
        uploads={
            "h, corrected": H,
            "p, corrected": [bought("P/1", 5, 10000), *P[1:], bought("P/1", 5, 5000)],
        },
        withdraws=("h", "p"),
    ),
    "a copy has a wrong amount": Follows(
        "document_differs", WRONG, {"h": H, "copy": WRONG_H}, H, withdraws=("copy",)
    ),
    "each of two copies has a wrong amount": Follows(
        "document_differs",
        WRONG,
        {"one": WRONG_H, "two": [H[0], bought("H/2", 9, 4000, B), H[2]]},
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
    "h/9a is not the supplier's H/9A, which was not booked": Follows(
        "number_written_differently",
        NUMBERS,
        {"h": [*H, bought("h/9a", 3, 5000)]},
        [*H, bought("H/19A", 3, 5000), bought("H/9A", 3, 7000)],
        uploads={"h, corrected": [*H, bought("H/19A", 3, 5000), bought("H/9A", 3, 7000)]},
        withdraws=("h",),
    ),
    "a purchase is wrong on two copies": Follows(
        "repeated_documents",
        WRONG_ON_ALL,
        {"one": WRONG_H, "copy": WRONG_H[::-1]},
        H,
        uploads={"corrected": H},
        withdraws=("one", "copy"),
    ),
    "the books have a wrong month": Follows(
        "booked_in_another_month",
        DATE,
        {"p": WRONG_MONTH},
        P,
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
    "and the entry of the document says it too": Follows(
        "an entry",
        DATE,
        {"p": WRONG_MONTH},
        P,
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
    "the books have a wrong month and a wrong amount": Follows(
        "an entry",
        DATE_AND_AMOUNTS,
        {"p": WRONG_MONTH_AND_AMOUNT},
        P,
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
    "the books have the day of booking": Follows(
        "reported_in_another_month",
        DATE,
        {"p": [*BOOKED_LATE, *P]},
        [*JULY_P, *P],
        uploads={"p, corrected": [*JULY_P, *P]},
        withdraws=("p",),
    ),
    "and the entry of that purchase says it too": Follows(
        "an entry",
        DATE,
        {"p": [*BOOKED_LATE, *P]},
        [*JULY_P, *P],
        uploads={"p, corrected": [*JULY_P, *P]},
        withdraws=("p",),
    ),
    "the books have the day of booking and a wrong amount": Follows(
        "an entry",
        DATE_AND_AMOUNTS,
        {"p": [*AND_WRONG, *P]},
        [*JULY_P, *P],
        uploads={"p, corrected": [*JULY_P, *P]},
        withdraws=("p",),
    ),
    "a supplier's credit note was not booked": Follows(
        "credit_note",
        NOT_BOOKED,
        {"p": P[:2]},
        P,
        uploads={"p, corrected": P},
        withdraws=("p",),
    ),
}


def registers(purchases: dict[str, Purchases]) -> list[Any]:
    return [
        stored(name, "purchase_register", (PURCHASE_HEADER + "".join(f"{row}\n" for row in rows)).encode())
        for name, rows in purchases.items()
    ]


def gstr2b(purchases: Purchases, month: int) -> Any:
    """What the suppliers reported of these purchases for a month."""
    sections: dict[str, dict[str, list[dict[str, Any]]]] = {
        "b2b": defaultdict(list),
        "cdnr": defaultdict(list),
    }
    for row in purchases:
        gstin, _, kind, number, day, _, taxable, igst, cgst, sgst, cess, _ = row.split(",")
        if f"-{month:02d}-2026" in day:
            item = {"dt": day, "rev": "N", "itcavl": "Y", "txval": float(taxable), "igst": float(igst)}
            item |= {"cgst": float(cgst), "sgst": float(sgst), "cess": float(cess)}
            if kind == "Invoice":
                sections["b2b"][gstin].append(item | {"inum": number})
            else:
                sections["cdnr"][gstin].append(item | {"ntnum": number, "typ": "C"})
    docdata = {
        "b2b": [{"ctin": gstin, "inv": items} for gstin, items in sections["b2b"].items()],
        "cdnr": [{"ctin": gstin, "nt": items} for gstin, items in sections["cdnr"].items()],
    }
    data = {"gstin": "29ZZZFN4321K1ZH", "rtnprd": f"{month:02d}2026", "docdata": docdata}
    return stored(f"2b-{month}", "gstr2b", json.dumps({"data": data}).encode())


def table_4_a_5(
    settings: Settings, held: dict[str, Purchases], reported: Purchases, month: int
) -> list[str | None]:
    days = date(2026, month, 1), date(2026, month, 31 if month == 7 else 30)
    return amounts(draft(settings, [*registers(held), gstr2b(reported, month)], *days)[1], "4(A)(5)")


def right(purchases: Purchases, month: int) -> list[str]:
    lines = [line.split(",") for line in purchases if f"-{month:02d}-2026" in line]
    signed = [(1 if line[2] == "Invoice" else -1, line) for line in lines]
    return [f"{sum((sign * Decimal(line[n]) for sign, line in signed), Decimal()):.2f}" for n in range(7, 11)]


def months_of(firm: Follows) -> list[int]:
    return [7, 9] if any("-07-2026" in line for line in firm.bought) else [9]


def told(settings: Settings, firm: Follows) -> list[str]:
    """What the match and the draft of September say of the firm's registers, for the finding."""
    statements = [gstr2b(firm.bought, month) for month in months_of(firm)]
    documents = [*registers(firm.registers), *statements]
    match, (result, _) = run(settings, documents), draft(settings, documents)
    texts = [f["suggested_fix"] for f in match.data["register_findings"] if f["finding"] == firm.finding]
    if firm.finding == "credit_note":
        texts = [m["suggested_fix"] for m in match.data["mismatches"] if m["document_type"] == "credit_note"]
    if firm.finding == "an entry":
        texts = [m["suggested_fix"] for m in match.data["mismatches"]]
    return texts + [note.message for note in result.notes if note.code == firm.finding]


@pytest.mark.parametrize("firm", FIRMS.values(), ids=FIRMS)
def test_a_firm_that_does_what_it_is_told_gets_the_credit_of_its_purchases(
    settings: Settings, firm: Follows
) -> None:
    assert any(sentence(firm.advice) in text for text in told(settings, firm))
    assert firm.advice in (*ADVICE[firm.finding], *IN_A_NOTE.get(firm.finding, ()))

    everything = firm.registers | firm.uploads
    kept = {name: rows for name, rows in everything.items() if name not in firm.withdraws}
    months = months_of(firm)
    for month in months:
        now = right(firm.bought, month)
        assert table_4_a_5(settings, kept, firm.bought, month) == now
        if firm.withdraws:  # until then there is no figure, or it is right already
            assert table_4_a_5(settings, everything, firm.bought, month) in ([None] * 4, now)
    if firm.uploads and firm.withdraws:  # and if they withdraw first, it is wrong or there is none
        at_once = {name: rows for name, rows in firm.registers.items() if name not in firm.withdraws}
        assert any(
            table_4_a_5(settings, at_once, firm.bought, month) != right(firm.bought, month)
            for month in months
        )


def test_why_the_whole_month_stays_while_a_part_is_missing_and_why_purchases_stay_on_one_of_two(
    settings: Settings,
) -> None:
    """The credit of what is on no register is lost, and the draft has a figure."""
    all_of_it = right([*H, *P], 9)
    assert table_4_a_5(settings, {"h": H, "p": P}, [*H, *P], 9) == all_of_it
    # The whole withdrawn: P's credit note is reported and on no register, so here there is no figure; without it, one.
    assert table_4_a_5(settings, {"h": H}, [*H, *P], 9) == [None] * 4
    assert table_4_a_5(settings, {"h": H}, [*H, *P[:2]], 9) == right(H, 9) != right([*H, *P[:2]], 9)
    # Taken out of both parts of the month, H/2 is on none.
    out_of_both = {"to the 8th": H[:1], "from the 10th": H[2:]}
    assert table_4_a_5(settings, out_of_both, H, 9) == right([H[0], H[2]], 9) != right(H, 9)


# -- The texts --------------------------------------------------------------------------------------------


def texts() -> dict[str, tuple[str, tuple[Advice, ...]]]:
    found = {name: (text, ADVICE[name]) for name, text in REGISTER_FIX.items()}
    found |= {f"note {name}": (text, IN_A_NOTE[name]) for name, text in MATCH_NOTES.items()}
    for name, dates_first in DATES_FIRST.items():  # each of these goes on with one of the two
        for kind in (name, f"note {name}"):
            text, advice = found[kind]
            found[kind] = (text + CLAIM, ())
            found[f"{kind}, with a date to compare"] = (text + dates_first, advice)
    with_amounts = OTHER_MONTH_AND_AMOUNTS_FIX + DATE_AND_AMOUNTS_FIRST
    return found | {
        "credit_note": (CREDIT_NOTE_FIX, ADVICE["credit_note"]),
        "an entry of the books": (ONLY_BOOKED_FIX["to_claim"] + DATE_FIRST, (DATE,)),
        "an entry of the books, of another year": (ONLY_BOOKED_FIX["another_year"], (DATE,)),
        "an entry of the books, other amounts": (DATE_AND_AMOUNTS_FIRST, (DATE_AND_AMOUNTS,)),
        "an entry of GSTR-2B": (OTHER_MONTH_FIX + DATE_FIRST, (DATE,)),
        "an entry of GSTR-2B, other amounts": (with_amounts, (DATE_AND_AMOUNTS,)),
    }


@pytest.mark.parametrize("name", texts())
def test_a_text_advises_only_what_is_followed_here(name: str) -> None:
    text, advice = texts()[name]
    says_only(text, [*map(sentence, advice), *([WITHDRAWING] if advice else [])])


def test_readme_and_the_summaries_advise_only_what_is_followed_here(settings: Settings) -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("**When there is no ITC figure for this**")[1]
    section = " ".join(section.split("**What else the match says of the registers.**")[0].split())
    wrong = (
        "The registers do not say the same of a document",
        "check the supplier's document: every register that is wrong or out of date has to be corrected or withdrawn. All "
        "lines of a document have to be on one register.",
    )
    says_only(section, [*map(bullet, (*IN_README, wrong)), WITHDRAWING])

    disagree = run(settings, [*registers({"h": H, "month": [*H, *P]}), gstr2b([*H, *P], 9)])
    assert disagree.outcome == "unknown" and "2 of the client's purchase registers" in disagree.summary
    says_only(disagree.summary, [WITHDRAWING])
    unreadable = run(settings, [stored("p", "purchase_register", b"no register"), gstr2b(H, 9)])
    assert unreadable.missing == ["document:p"]
    says_only(unreadable.summary, [WITHDRAWING])
    not_booked = "Book them as reported, upload the register again and then withdraw the old one, or enter "
    says_only(credit_note_summary([CREDIT_NOTE]), [not_booked, WITHDRAWING])


def test_every_advice_is_followed() -> None:
    followed = {(firm.finding, firm.advice) for firm in FIRMS.values()}
    advised = {
        (name, advice) for texts in (ADVICE, IN_A_NOTE) for name, ways in texts.items() for advice in ways
    }
    assert followed == advised
