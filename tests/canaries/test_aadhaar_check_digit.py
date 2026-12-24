"""Every Aadhaar number is recognised by its check digit, whatever its digits are (ISS-0080).

Sources: CLAUDE.md "Data protection" (PAN, Aadhaar, TFN and bank numbers "masked in the UI and never sent to logs,
alerts or model prompts") and "Canary tests". The check digit: Verhoeff's, by UIDAI's working paper "A UID Numbering
Scheme" (https://web.archive.org/web/20140611025606/http://uidai.gov.in/UID_PDF/Working_Papers/A_UID_Numbering_Scheme.pdf,
as python-stdnum cites it for its Aadhaar check); how it is worked out:
https://en.wikipedia.org/wiki/Verhoeff_algorithm.

``passes`` below works from that definition and shares nothing with app/masking.py: numbers that the app itself calls
valid cannot show that it misses some. Every digit stands once in every place of a number (0 and 1 not in the first,
where no Aadhaar number has them), and with the eleventh place every check digit comes up. So a wrong entry in a
table of the app's, or two that changed places, fails a case here (tried: 990 wrong tables).

All numbers are synthetic: 2345 6789 012 or 9876 5432 109 with one digit changed, and a check digit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, ClassVar

import pytest
from fastapi.testclient import TestClient

from app.agents import AGENTS, Agent, AgentContext, AgentInfo
from app.agents.base import Access
from app.api import create_app
from app.orchestrator import Orchestrator
from app.schemas import AgentResult, Outcome
from app.task_types import Payload
from tests.acceptance_support import Harness, empty_database, make_settings
from tests.m2_support import upload_ok
from tests.m3_support import audit_rows

FIRM = "firm-canary"
CLIENT = "canary-client"

# -- the check digit -------------------------------------------------------------------------------

STEP = (1, 5, 7, 6, 2, 8, 3, 0, 9, 4)  # the permutation (1 5 8 9 4 2 7 0)(3 6), taken once for each place


def times(a: int, b: int) -> int:
    """Two elements of the dihedral group of order ten: 0 to 4 turn a pentagon, 5 to 9 turn it over as well."""
    turned = a % 5 + (b if a < 5 else -b)
    return turned % 5 + (5 if (a < 5) != (b < 5) else 0)


def passes(number: str) -> bool:
    total = 0
    for place, digit in enumerate(map(int, reversed(number))):
        for _ in range(place):
            digit = STEP[digit]
        total = times(total, digit)
    return total == 0


def with_check_digit(eleven: str) -> str:
    (number,) = (eleven + last for last in "0123456789" if passes(eleven + last))
    return number


# -- the numbers -----------------------------------------------------------------------------------

STEMS = ("23456789012", "98765432109")
PLACES = {
    f"place-{at + 1}": [
        with_check_digit(stem[:at] + digit + stem[at + 1 :])
        for stem in STEMS
        for digit in ("23456789" if at == 0 else "0123456789")
    ]
    for at in range(11)
}


def grouped(number: str) -> str:
    return f"{number[:4]} {number[4:8]} {number[8:]}"


def others(number: str) -> list[str]:
    """The same eleven digits with each of the nine wrong check digits."""
    return [number[:-1] + last for last in "0123456789" if last != number[-1]]


def paid_to(number: str) -> str:
    return f"paid to {grouped(number)} in full"


def order(digits: str) -> str:
    return f"order {digits} of 12 units"


def masked(number: str, before: str, after: str, shown: object) -> bool:
    """Whether ``shown`` is the text around a mask that keeps no more than the last four digits."""
    m = re.fullmatch(f"{re.escape(before)}(.+?){re.escape(after)}", str(shown))
    left = re.sub(r"\D", "", m[1]) if m else number
    return m is not None and len(left) <= 4 and number.endswith(left)


# -- what a user reads -----------------------------------------------------------------------------


class Quoting(Agent):
    """Intake for these tests: returns the texts it was given as what its result misses."""

    info: ClassVar[AgentInfo] = AgentInfo(
        name="intake",
        title="Intake (canary double)",
        job="Quotes the texts of a test.",
        access=Access.MAILBOX_OR_UPLOAD,
        pricing="n/a",
        consumes=("document.received",),
    )

    def __init__(self, texts: list[str]) -> None:
        self._texts = texts

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        return AgentResult(outcome=Outcome.UNKNOWN, summary="quoted", missing=self._texts)


@dataclass(frozen=True)
class Shown:
    on_screen: dict[str, str]
    in_audit: dict[str, str]

    def places(self, text: str) -> tuple[str, str]:
        return self.on_screen[text], self.in_audit[text]


def seed(h: Harness) -> None:
    h.seed_tenant(FIRM, "Canary firm")
    h.seed_client(FIRM, CLIENT, "Canary client", "in", None)


@pytest.fixture(scope="module")
def shown(tmp_path_factory: pytest.TempPathFactory) -> Shown:
    """Every text as the task shows it, and as the audit log holds it."""
    settings = make_settings(tmp_path_factory.mktemp("aadhaar"))
    empty_database(settings.database_url)
    numbers = dict.fromkeys(number for of_place in PLACES.values() for number in of_place)
    texts = [paid_to(number) for number in numbers]
    texts += dict.fromkeys(order(digits) for number in numbers for digits in others(number))
    with TestClient(create_app(settings)) as api:
        h = Harness(api=api, settings=settings)
        seed(h)
        document = {
            "client_id": CLIENT,
            "source": "email",
            "filename": "note.pdf",
            "content_type": "application/pdf",
            "sha256": "a" * 64,
        }
        queued = h.submit(FIRM, "document.received", document)
        assert queued.status_code == 202, queued.text
        agents = {**AGENTS, "intake": Quoting(texts)}
        assert Orchestrator(h.factory, h.settings, agents=agents, worker_id="canary").run_once()
        on_screen = h.task(FIRM, queued.json()["id"])["result"]["missing"]
        in_audit = json.loads(audit_rows(h)[-1][3])["missing"]
        h.factory.kw["bind"].dispose()
    return Shown(dict(zip(texts, on_screen, strict=True)), dict(zip(texts, in_audit, strict=True)))


@pytest.mark.parametrize("place", PLACES)
def test_aadhaar_number_is_masked_whatever_its_digits(shown: Shown, place: str) -> None:
    """Source: CLAUDE.md "Data protection"; the check digit: module docstring. With each digit in this place, the
    number is masked in the task and in the audit log."""
    readable = [
        number
        for number in PLACES[place]
        for text in shown.places(paid_to(number))
        if not masked(number, "paid to ", " in full", text)
    ]
    assert readable == []


@pytest.mark.parametrize("place", PLACES)
def test_twelve_digits_with_a_wrong_check_digit_stay_readable(shown: Shown, place: str) -> None:
    """Source: app/masking.py ("confirmed with their check digits to keep ordinary amounts readable"); what is
    masked before it is stored is lost. An order number is no Aadhaar number for having twelve digits."""
    lost = [
        text
        for number in PLACES[place]
        for text in map(order, others(number))
        if shown.places(text) != (text, text)
    ]
    assert lost == []


# -- the other ways in -----------------------------------------------------------------------------

EIGHT, NINE = (with_check_digit(f"2345{digit}789012") for digit in "89")


def test_aadhaar_number_in_a_client_profile_is_masked_in_the_audit_log(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and "Audit trail" (exported for peer review). A fact named for an Aadhaar
    number is masked as text, as a JSON number and in a list; one with a wrong check digit is some other number."""
    seed(harness)
    facts: dict[str, Any] = {
        "aadhaar_no": grouped(EIGHT),
        "uid": int(NINE),
        "karta_details": [f"Aadhaar {EIGHT}"],
        "aadhaar_enrolment": int(others(EIGHT)[0]),
    }
    answer = harness.put_profile(FIRM, CLIENT, facts)
    assert answer.status_code == 200, answer.text
    audited = json.loads(audit_rows(harness)[-1][3])["profile"]
    assert masked(EIGHT, "", "", audited["aadhaar_no"])
    assert masked(NINE, "", "", audited["uid"])
    assert masked(EIGHT, "Aadhaar ", "", audited["karta_details"][0])
    assert audited["aadhaar_enrolment"] == facts["aadhaar_enrolment"]


def test_aadhaar_number_in_a_file_name_is_masked(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection". In the name that the upload and the list of documents show, and in the
    audit log."""
    seed(harness)
    uploads = {
        number: upload_ok(harness, FIRM, CLIENT, f"aadhaar_{written}.pdf", number.encode())
        for number, written in ((EIGHT, EIGHT), (NINE, grouped(NINE)))
    }
    listed = harness.api.get(f"/api/clients/{CLIENT}/documents", headers=harness.headers(FIRM)).json()
    by_id = {document["document_id"]: document["filename"] for document in listed}
    for number, upload in uploads.items():
        for name in (upload["filename"], by_id[upload["document_id"]]):
            assert masked(number, "aadhaar_", ".pdf", name), name
        audit = "\n".join(" ".join(row) for row in audit_rows(harness))
        assert number not in audit and grouped(number) not in audit
