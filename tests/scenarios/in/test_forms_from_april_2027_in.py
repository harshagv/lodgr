"""GSTR-1 and GSTR-3B from April 2027 on: no figures until the new forms are in the rules.

Decided by the user on 2027-01-02. They were shown seven points with the rules of the GSTR-1 (test_gstr1_draft_in.py has them all); the sixth is:
"From the April 2027 return on there is no GSTR-1 or GSTR-3B draft until the new forms are in the rules." Asked "Accept the twelve GSTR-1 rules
and the seven points, with 200 registers as the limit?", they answered: "Yes, accept all". What is written below in more detail is Team 1's.

What it guards against: figures on a form that has changed. They would look right and stand in the wrong rows.

Read on 2027-01-02:
- CBIC's note for the public consultation: https://static.mygov.in/static/resources/s3fs-public/2026-10/mygov_1793130975_58d46cae.pdf. The GST
  Council recommended changed forms on 8 October 2026, for the returns from April 2027 on (paragraph 7); the drafts were open for comments until
  30 November 2026 (paragraph 9). In the GSTR-3B reclaimed credit gets a row of its own, 4(AA), and the figures have to be those of the GSTR-1 and
  of GSTR-2B (rule 61(1A) and (1B)). The GSTR-1 gets rows of its own for sales through an e-commerce operator and some of those to a SEZ,
  and a column for goods or services, and one for the table that a note belongs to.
- No notification of it was found, so nothing of it is in effect. If it comes for another month, the last day of the rules below changes, and
  these cases with it.
- Rules: packs/in/gst/gstr1_tables/ and packs/in/gst/gstr3b_tables/, which end on 2027-03-31; packs/README.md "GSTR-1 and GSTR-3B from April 2027".
Golden: in-gstr3b-2026-09 and in-gstr1-2026-09, with the documents of September 2026 dated in March or April 2027: the same sales and purchases
have the same figures in every month of the form.

Rules (Team 1, 2027-01-02)
==========================

1. **The last return with figures is that of March 2027**, and for a quarterly filer's GSTR-3B that of January to March 2027. What counts is the last
   day of the period, and not the day on which the return is drafted.
2. **From April 2027 on no figure is known.** ``missing`` has ``rule.<id>`` for every table rule of the form and nothing else, and a GSTR-1 has no
   rows. Nothing is worked out by the rules that have ended, and no line of a register is named as wrong: there is nothing to correct.
3. **The draft says why.** The summary of its task says in one sentence that it is for want of rules, and up to which month Lodgr has them; for a
   period before the first one, from which month on (April 2026). It says that the return has to be made on the GST portal. It does not tell to
   upload, correct or withdraw a file, as that changes nothing. A return for which there are rules says nothing of it.
4. **The due dates go on** (tests/rules/in/gstr1.yaml and gstr3b.yaml): these returns have to be filed all the same, so the calendar has them.

What stays as it is: amounts can be entered by hand into an empty GSTR-3B (tests/m3_support.py item 7), with the red flag ``drafted_without_figure``
(tests/scenarios/test_drafted_without_figure.py). Lodgr then has the rows of the old form. Whether it should refuse that from April 2027 on is a
question to the user.

NOT COVERED: a return of April 2027 that was drafted before the rules ended. A changed rule pack makes no result older
(tests/scenarios/test_results_of_older_logic.py item 2); a GSTR-3B is older all the same, as its number goes up in the same days (ISS-0166).
"""

from __future__ import annotations

import re

from tests.acceptance_support import Harness, golden, load_json
from tests.gstr1_support import ALL_FIELDS, REGISTER, Filers, golden_draft, golden_register, sale, sentence
from tests.m3_support import IN_DATASET, IN_DOCS, in_document, unknown_fields

MARCH, APRIL = ("2027-03-01", "2027-03-31"), ("2027-04-01", "2027-04-30")
APRIL_TO_JUNE = ("2027-04-01", "2027-06-30")
BEFORE = ("2026-03-01", "2026-03-31")  # the month before the first one of the rules
# The last and the first month of the rules, however it is written.
ENDED, BEGAN = r"\bmar(ch)? 2027|2027-03|\b0?3[-/]2027", r"\bapr(il)? 2026|2026-04|\b0?4[-/]2026"
GSTR3B_RULES = [
    f"rule.in.gst.gstr3b.{name}"
    for name in ("table_3_1_a", "table_3_1_b", "table_3_1_c", "table_3_1_e", "table_4_a_5")
]
GSTR1_RULES = [
    f"rule.in.gst.gstr1.{name}"
    for name in ("rates", "table_4a", "table_5", "table_6a", "table_6b", "table_7", "table_8", "table_9b")
]


def moved(content: bytes, month: int) -> bytes:
    """A golden file of September 2026, and what it has of October, dated in this month of 2027 and in the next one."""
    return (
        content.replace(b"-09-2026", b"-%02d-2027" % month)
        .replace(b"-10-2026", b"-%02d-2027" % (month + 1))
        .replace(b'"092026"', b'"%02d2027"' % month)
    )


def documents(month: int) -> dict[str, bytes]:
    """All that a GSTR-3B is made from: the sales register, the purchase register and the GSTR-2B."""
    return {name: moved(in_document(name), month) for name in IN_DOCS}


def says_why(summary: str, month: str) -> None:
    """Rule 3. ``month`` is ENDED or BEGAN."""
    sentence(summary, r"\brules?\b", month)
    assert re.search(r"\bportal\b", summary, re.IGNORECASE), summary
    assert not re.search(r"\b(upload|correct|withdr)", summary, re.IGNORECASE), summary


def says_nothing_of_it(summary: str) -> None:
    """Rule 3, for a return with figures: no sentence has the rules and one of the two months."""
    for text in re.split(r"(?<=\.)\s+", summary):
        found = [re.search(words, text, re.IGNORECASE) for words in (r"\brules?\b", f"{ENDED}|{BEGAN}")]
        assert not all(found), summary


def test_a_gstr3b_has_figures_up_to_march_2027(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, dated in 2027. Rules 1 and 2: in March 2027 all 24 figures are those of the golden draft. In April, and in the
    quarter from April to June, the same documents give none, and every table rule is missing."""
    filers = Filers(harness)
    expected = load_json(golden(IN_DATASET) / "expected" / "gstr3b_draft.json")
    got = filers.drafted(filers.client(documents(3)), {}, "GSTR-3B", MARCH)
    assert got.amounts == {f["field"]: f["amount"] for f in expected["figures"]}
    assert (got.task["outcome"], got.ret["missing"]) == ("ok", [])
    says_nothing_of_it(got.summary)
    april = filers.client(documents(4))
    for period in (APRIL, APRIL_TO_JUNE):
        got = filers.drafted(april, {}, "GSTR-3B", period)
        assert sorted(got.ret["missing"]) == GSTR3B_RULES, period
        assert set(got.amounts.values()) == {None} and len(unknown_fields(got.ret)) == 24, period


def test_a_gstr3b_without_rules_says_so(harness: Harness) -> None:
    """Rule 3: the summary of the draft says that Lodgr has rules up to March 2027, or from April 2026 on, and that the return is made on
    the portal. Before, it said "24 figures (24 unknown)" and no more."""
    filers = Filers(harness)
    firm = filers.client({REGISTER: moved(golden_register(REGISTER), 4)})
    for period, month in ((APRIL, ENDED), (APRIL_TO_JUNE, ENDED), (BEFORE, BEGAN)):
        says_why(filers.drafted(firm, {}, "GSTR-3B", period).summary, month)


def test_a_gstr1_has_figures_up_to_march_2027(harness: Harness) -> None:
    """Golden: in-gstr1-2026-09, dated in 2027. Rules 1 and 2: in March 2027 all 34 figures and all rows are those of the golden draft. In April
    the same register gives none, every rule is missing, and a line with a wrong customer is not named."""
    filers = Filers(harness)
    expected = golden_draft("gstr1_draft.json")
    march = filers.client({REGISTER: moved(golden_register(REGISTER), 3)})
    got = filers.drafted(march, {}, period=MARCH)
    assert got.amounts == {f["field"]: f["amount"] for f in expected["figures"]}
    day = {None: None} | {f"2026-09-{n:02}": f"2027-03-{n:02}" for n in range(1, 31)}
    assert got.rows == [
        {
            **r,
            "document_date": day[r["document_date"]],
            "lineage": [f"{REGISTER}:{x.removeprefix('line:')}" for x in r["lineage"]],
        }
        for r in expected["rows"]
    ]
    says_nothing_of_it(got.summary)
    wrong = sale("NA", "N/1", "100.00", half="9.00", day="05-04-2027") + "\n"
    april = filers.client({REGISTER: moved(golden_register(REGISTER), 4) + wrong.encode()})
    got = filers.drafted(april, {}, period=APRIL)
    assert sorted(got.ret["missing"]) == GSTR1_RULES
    assert (unknown_fields(got.ret), got.rows) == (ALL_FIELDS, [])


def test_a_gstr1_without_rules_says_so(harness: Harness) -> None:
    """Rule 3, as for the GSTR-3B."""
    filers = Filers(harness)
    firm = filers.client({REGISTER: moved(golden_register(REGISTER), 4)})
    for period, month in ((APRIL, ENDED), (BEFORE, BEGAN)):
        says_why(filers.drafted(firm, {}, period=period).summary, month)
