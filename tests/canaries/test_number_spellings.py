"""Identifiers are masked however people write them, and ordinary text is not (ISS-0071).

Sources: CLAUDE.md "Data protection" (PAN, Aadhaar, TFN and bank numbers "masked in the UI and never sent to
logs, alerts or model prompts") and "Canary tests"; the user's decisions of 2026-12-23 (ISS-0068: more words
announce a bank number, for every use of the masker; a GSTIN stays readable, though it holds its owner's PAN;
names and other words may stay). It goes on from tests/canaries/test_server_log.py, rule 2: how a number is
written does not matter. What bank wording was checked is under "Wording" below.

THE CONTRACT, for whatever is masked before it is stored, shown or logged: agents' summaries, errors and
``missing``, reasons and notes, file names, the audit log, the server's and the worker's log.

1. **Words that call a number a bank number.** Capitals do not matter.

   Account words: ``account``, ``a/c``, ``acct``, ``BSB``; also at the end of a longer name (``bank_account``,
   ``bankAccount``); and ``bank accounts``, the plural only with "bank". Short words: ``acc``, ``ac``, which mean
   other things too. ``A-c`` and ``A_c``: "A/c" in a file name, which cannot hold a "/".
   Number words: ``no``, ``nos``, ``num``, ``number``, ``numbers``, ``#``, with or without a dot. They follow the
   account word directly or after spaces, ".", "_" or "-" (``Acc. No.``, ``account_no``, ``accountNumber``).

   | before the number | masked from |
   |---|---|
   | (a) any account word, short word, ``A-c`` or ``A_c`` with a number word, then any signs | 6 digits |
   | (b) an account word alone, then nothing, a space, ":", "-", "=" or "_" | 6 digits |
   | (b) a short word alone, then ":" or "=" | 6 digits |
   | (c) an account word or a short word alone, then any other signs, or a short word and a space | 8 digits |

   Signs: spaces and line breaks, as many as there are; ``: ; = , . # - _ ( [ | >`` and quotes, also several
   (``":"``, ``:-``); the word "is". In (b), quotes may stand around ":" and "=" (JSON), and a count from 1 to
   99 before them (``bank_account_2: ...``). The rest of the text stays as it is.

2. **Client profiles, and any other data in the audit log.** The name of a fact counts as the word before its
   value, also for a JSON number and for each value of a list. There is less doubt here than in a sentence, so
   the words of rule 1 count anywhere in the name (``bank_account_zzz``, also ``account_code``), and any number of
   8 digits or more in the value is masked, wherever it stands there. A JSON number is also masked when the name
   has ``tfn``, ``tax_file_number``, ``aadhaar``, ``aadhar`` or ``uid`` in it and it is one. Any other JSON number
   stays a number.
   In place of a number stands the masked text, as in a sentence. An identifier in a name is masked too. If two
   names become the same, both entries stay, told apart in any way that shows no more of the number.
   Only the audit log: the profile the firm stored and reads back stays exactly as it was entered.

3. **Spaces and dashes.** Between the groups of an Aadhaar number, a TFN or a bank number, and between a word and
   its number, any space (no-break, narrow, thin, figure ...) and any dash (hyphen, non-breaking hyphen, figure,
   en, minus ...) count as the plain ones do; between the groups of an Aadhaar number or a TFN also two spaces.
   The same when they are percent-encoded (``%C2%A0``) or written as quoted data has them (``\\xa0``, ``\\u202f``).
   An ABN written so stays readable.

4. **Joined to the word that names it:** a PAN directly after ``PAN`` or ``Form16`` (``Form16A``), an Aadhaar number
   after ``Aadhaar``, ``Aadhar`` or ``UID``, a TFN after ``TFN``; and a PAN with a year (20xx) directly behind.

5. **What stays readable,** also after a word of rule 1 or 2:
   dates (2026-09-01, 01-09-2026), months (2026-09), financial years (2026-27, 2026-2027, 2026–27); amounts with
   two decimals (120000.50); ids and hashes (UUID, 32 or 64 hexadecimal digits); numbers with fewer digits than the
   table says, such as ledger codes; and whatever another word separates from the account word: ``account_code``,
   ``AccountID``, "Accounts receivable 120000", "a/c payee 500000". Everywhere: GSTINs, ABNs, IFSCs, invoice
   numbers, names of banks, and digits joined to any other word (``INV876543367``). A number of nine or twelve
   digits that stands alone and has the check digits of a TFN or an Aadhaar number is masked, as today.

RULINGS, where neither CLAUDE.md nor the user had settled it (reasons and measurements: ISS-0071, TEAM 1):
"account 120000", a whole number of 6 digits or more, stays masked as today: it cannot be told from an account
number. A BSB is masked after "BSB", as today. 8 digits for (c): "paid on account, 120000", "AC 230000 units".

NOT COVERED, and not tested: a bank number with no such word before it, with other words or a date between ("A/c with
ZZZ Bank 0012..."), the second of two ("from A/c 0012... to 0013..."), or with letters in it; the number after an
IFSC, which in Indian statements is often the reference of a UPI payment; a compact date (20260901) after a word,
which is masked; whether a date or an amount that directly follows a masked number is masked with it.

Wording: "account no.", "Beneficiary A/c Number:", "Account number" (Kotak Mahindra Bank, RTGS/NEFT form,
https://www.kotak.bank.in/content/dam/Kotak/Customer-Service/Download-Forms/Personal-Banking/Remittance/rtgs-and-neft-form-semi-editable-23oct.pdf);
``BankAccountNo``, up to 20 characters (income-tax return schema,
https://schemas.liquid-technologies.com/ITR/2018/ITR-4/bankdetailtype.html); "BSB Number" 062-000, "Account Number" of 1
to 9, and both as one number (Westpac, https://paymentsplus.westpac.com.au/docs/file-formats/australian-payment-import-csv/);
``BankAccountNumber`` "062-021-0000000" and account ``Code`` "999" (Xero, https://app.unpkg.com/xero-node@2.5.3/files/docs/Accounts.md).
"Acc" and "Ac" come from ISS-0071; no official form with them was found.

How: a number to be masked stands between « and » in the cases below, which are taken out before the text is used.
What is shown there is a mask with its last four characters at most; the text around it is the same. The bulk goes
through one run of an agent and is read where a user reads it, in the task and in the audit log; the other doors
get a few cases of each rule, among them the log of ``python -m app serve``. Each number is in one case only, so
that a leak names its case. All are synthetic: a ZZZ prefix for a PAN, a GSTIN and an IFSC, made-up numbers with
valid check digits for Aadhaar and TFN, ABNs with the 9000000xx tail, made-up account numbers.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.agents import AGENTS, Agent, AgentContext, AgentInfo
from app.agents.base import Access
from app.api import create_app
from app.orchestrator import Orchestrator
from app.schemas import AgentResult, Outcome
from app.task_types import Payload
from tests.acceptance_support import Harness, empty_database, make_settings, read_only_connection
from tests.m2_support import upload_ok
from tests.m3_support import IN_DATASET, PEOPLE_IN, audit_rows, seed_firm, upload_as, withdraw_ok
from tests.process_support import SERVE_WITH_PROBES, Asked, Served, leaks, new_database, serve

FIRM = "firm-canary"
CLIENT = "canary-client"

# -- the cases of rules 1, 3 and 4 -----------------------------------------------------------------

BANK_WORDS: dict[str, list[str]] = {
    # masked today, and to stay so
    "as-before": [
        "ZZZ Bank A/c No: «50100123456011», branch 12",
        "paid to account «001234567012» by cheque 000103",
        "Acct # «001234567013» closed",
        "Account No          :   «001234567014»\nBranch 12",
        "Account Number\n«001234567015»\nSavings",
        "BSB «062-016» account number «1234 5016»",
        "AccountNo«001234567017».pdf",
        "the account «123018» of the client",
        "account num «001234567131» closed",
        "a/c - «123136» closed",
        "Account«123137».pdf",
    ],
    "sentence": [
        "The account number is «001234567021», as the bank confirmed.",
        "please debit my account no. is: «001234567022»",
        "Account No. («50100123456023»)",
        "refund to A/c Nos. «001234567024» and by cheque",
        "account_no «123025» was closed",
        "A/c Num. «001234567132»",
        "account numbers: «001234567133»",
        "Account No. [«001234567134»]",
    ],
    "label": [
        "A/C NO:- «001234567031» SB",
        "Account No. ............ «001234567032»",
        "A/c. No. «001234567033»",
        "Acct. No. : «001234567034»",
    ],
    "query-string": [
        "account=«001234567041»&from=2026-09-01",
        "ifsc=ZZZZ0001234&account_no=«50100123456042»&page=2",
        "accountNumber=«123043»&page=2",
    ],
    "json": [
        '{"account_no": "«001234567051»", "ifsc": "ZZZZ0001234"}',
        '{"bank_account":"«123052»","page":2}',
        '{"BankAccountNo": «1234567053», "BankName": "ZZZ Bank"}',
        "{'accountNumber': '«50100123456054»', 'page': 2}",
    ],
    "csv-and-xml": [
        "Account No,«001234567061»,ZZZZ0001234",
        '"Account Number","«50100123456062»","Savings"',
        "A/c No;«001234567063»;SB",
        "A/c No|«001234567064»|SB",
        "<AccountNumber>«001234567065»</AccountNumber>",
    ],
    "file-name": [
        "acct_«001234567071».pdf",
        "statement_account_no_«123072»_v2.pdf",
        "A-c No. «001234567073».pdf",
        "A_c_No_«001234567074».csv",
        "acc.no.«123075».xlsx",
        "acct_«123138».pdf",
    ],
    "longer-name": [
        "bank_account_no: «001234567081»",
        "beneficiary_account_number = «50100123456082»",
        "bankAccountNumber: «001234567083»",
        "beneficiaryAcctNo=«123084»",
        "bank_account_2: «001234567085»",
        "bank accounts: «001234567086»",
        "clientBsb=«062-135»",
        "bank_account_2: «123140»",
    ],
    "quoted-data": [
        r"{'note': 'A/c No.\n«001234567091»'}",
        r"'Account Number\t«123092»'",
        r"{\"account_no\": \"«001234567093»\"}",
    ],
    "australian": [
        "BSB: «062-101» Acc: «123101»",
        "BSB «062-102» Acc «12345102»",
        "BSB/Acc «062-103 12345103»",
        "BSB Number,«062-104»,Account Number,«123456114»",
        '"BankAccountNumber": "«062-021-0012105»"',
        "bsb=«062106»&acc=«123106»",
    ],
    "short-word": [
        "Acc. No. «123111»",
        "ACNO «001234567112»",
        "Ac No: «001234567113»",
        "acc #«123114»",
        "acc = «123115»",
        "SB ac «50100123456116»",
        "acc-«12345117».pdf",
        "ac: «123139»",
    ],
    "account-and-other-signs": [
        "the client's account («001234567121») is closed",
        "Account,«12345122»,ZZZ Bank",
        "unknown account '«001234567123»'",
        "the account is «001234567124» at the same bank",
        "Account|«50100123456125»|Savings",
    ],
}

SPACES_AND_DASHES: dict[str, list[str]] = {
    "no-break-space": [
        "Aadhaar «2345\u00a06789\u00a00176» seen",
        "TFN «876\u00a0543\u00a0253» seen",
        "A/c\u00a0No.\u00a0«0012\u00a03456\u00a07201» seen",
    ],
    "narrow-no-break-space": [
        "Aadhaar «2345\u202f6789\u202f0182» seen",
        "TFN «876\u202f543\u202f261» seen",
        "A/c No. «0012\u202f3456\u202f7202» seen",
    ],
    "thin-and-figure-space": [
        "Aadhaar «2345\u20096789\u20090195» seen",
        "TFN «876\u2007543\u2007288» seen",
        "account number «0012\u20093456\u20097203» seen",
        "TFN «876\u2003543\u2003533» seen",
    ],
    "non-breaking-hyphen": [
        "Aadhaar «2345\u20116789\u20110202» seen",
        "TFN «876\u2010543\u2011296» seen",
        "A/c No. «0012\u20113456\u20117204» seen",
    ],
    "en-dash-and-minus": [
        "Aadhaar «2345\u20136789\u20130218» seen",
        "TFN «876\u2212543\u2212308» seen",
        "Account No. \u2013 «0012\u20133456\u20137205» seen",
        "TFN «876\u2012543\u2012541» seen",
        "TFN «876\u2014543\u2014568» seen",
    ],
    "two-spaces": [
        "Aadhaar «2345  6789  0225» seen",
        "TFN «876  543  316» seen",
        "A/c No. «0012  3456  7206» seen",
    ],
    "quoted-data": [
        r"{'note': '«2345\xa06789\xa00239»'}",
        r"{'note': '«876\u202f543\u202f324»'}",
        r"{'note': 'A/c\xa0No.\xa0«0012\xa03456\xa07207»'}",
        r'{"note": "«2345\u00a06789\u00a00241»"}',
    ],
}

JOINED: dict[str, list[str]] = {
    "pan": ["PAN«ZZZPA3001Q» on file", "pan«zzzpb3002q».pdf"],
    "form16": ["form16«ZZZPC3003Q».pdf", "Form 16«ZZZPD3004Q» of the client", "FORM16A«ZZZPE3005Q».pdf"],
    "year-behind": ["«ZZZPF3006Q»2026-27.pdf", "form16_«ZZZPG3007Q»2026.pdf"],
    "aadhaar": ["AADHAAR«234567890256» on file", "aadhar«2345 6789 0260».pdf", "UID«234567890273»"],
    "tfn": ["TFN«876543332» on file", "tfn«876 543 340».pdf"],
}

# -- the cases of rule 5 ---------------------------------------------------------------------------

WRONGLY_MASKED_TODAY: dict[str, list[str]] = {
    "date": [
        "the account 2026-09-01",
        "account 2026-09-01 10:30:15",
        "a/c 01-09-2026",
        "the account 2026-09-01 to 2026-09-30",
    ],
    "month-or-financial-year": ["account 2026-09", "loan account 2026-27", "account: 2026-2027"],
    "amount": [
        "account: 120000.50",
        "paid to the account 500000.00 in all",
        "a/c - 120000.50",
        "account -120000.50",
    ],
    "id": ["account 12345678-1234-4abc-8abc-123456789abc"],
}

READABLE: dict[str, list[str]] = {
    "dates-and-years": [
        "account=2026-09-01&to=2026-09-30",
        "account_2026-09-01.csv",
        '{"account": "2026-09-01"}',
        "account_no: 2026-09-01",
        "loan account 2026–27",
        "accounts 2026-2027",
        "Reconciled the bank account for 2026-07-01/2026-09-30",
    ],
    "amounts": [
        "cash account = 120000.50",
        '{"account": 120000.50}',
        "received on account (120000.50)",
        "account 1,20,000.50 and 876,543,202.00",
        "paid on account, 120000 in all",
        "received on account (120000)",
        "the account is 1500000 in debit",
        "It was paid to the account. 120000 remains.",
        "Accounts receivable 120000, accounts payable: 12000000",
        "a/c payee 500000.00",
        "a/c payee cheque 50000000",
        "account balance 12000000, account total: 12000000",
    ],
    "ledger-codes": [
        '"account_code": "404"',
        "account_code: 404100",
        '"AccountCode": "40410000"',
        "coded to account 4010, not account=4020",
        "xero_bank_account: 090",
        "unknown account '404100'",
        "Accounts 4010 and 4020",
    ],
    "ids-and-hashes": [
        "AccountID 12345678-1234-4abc-8abc-123456789abc",
        "account_id=12345678-1234-4abc-8abc-123456789abc",
        '"account": "12345678-1234-4abc-8abc-123456789abc"',
        "account=" + "1234567890abcdef" * 2,
        "task f876543229c04e6c9d3f1a2b3c4d5e6f of 1abcfa1234b98c04e6c9d3f1a2b3c4d5",
        "sha256 " + "0d2c876543202abc" * 4,
        "tasks 876543517c04e6c9d3f1a2b3c4d5e6f0 and abcfa1234b98c04e6c9d3f1a2b3c4d5e",
        "tasks c04e6c9d3f1a2b3c4d5e6f0a876543525 and 9d3f1a2b3c4d5e98c04e6cabcfa1234b",
        "uid f234567890130bcd9d3f1a2b3c4d5e6f",
        "account_id: 40410000",
    ],
    "other-meanings": [
        "AC 230000 units, ACC 1234567 bags",
        "the accountant 1234567890 was asked",
        "the account no longer holds 12000000",
        "membership_number 12345678",
        "an account of 12000000 units was given",
    ],
    "public-numbers": [
        "GSTIN 29ZZZCK0001A1ZQ, GSTIN29ZZZCK0001A1ZQ, gstr2b_29ZZZCK0001A1ZQ_092026.json",
        "account=29ZZZCK0001A1ZQ",
        "ABN 11 900 000 017 or 11900000017",
        "ABN 17\u00a0900\u00a0000\u00a0076, ABN 32–900–000–025, ABN 38  900  000  084",
        r"{'abn': '53\xa0900\xa0000\xa0033'}",
        "IFSC ZZZZ0001234 of ZZZ Bank Current Account",
    ],
    "invoice-numbers": [
        "INV-2026-000123, bill 123456",
        "INV876543367, REF234567890287, bill_no123456789",
        "invoice 1234567890 for 12 units, order 2345678904067",
    ],
}

GROUPS = (BANK_WORDS, SPACES_AND_DASHES, JOINED, WRONGLY_MASKED_TODAY, READABLE)
ALL = [case for group in GROUPS for cases in group.values() for case in cases]

# -- reading what is shown -------------------------------------------------------------------------

_MARKED = re.compile("«(.+?)»")


def unmarked(case: str) -> str:
    return re.sub("[«»]", "", case)


def _plain(number: str) -> str:
    """Letters and digits of a number, with percent-encoding and the escapes of quoted data undone."""
    escapes = re.sub(r"\\(?:x[0-9a-f]{2}|u[0-9a-f]{4})", " ", unquote(unquote(number)))
    return re.sub(r"[^0-9A-Za-z]", "", escapes)


def wrong(case: str, shown: str) -> bool:
    """Whether ``shown`` has more than the last four characters of a marked number, nothing in its place, or
    other text around it."""
    parts = _MARKED.split(case)
    around = "(.+?)".join(re.escape(part) for part in parts[::2])
    m = re.fullmatch(around, shown, re.DOTALL)
    if m is None:
        return True
    left = [_plain(mask) for mask in m.groups()]
    numbers = [_plain(number) for number in parts[1::2]]
    return any(len(rest) > 4 or not number.endswith(rest) for number, rest in zip(numbers, left, strict=True))


def faults(cases: list[str], *shown: dict[str, str]) -> dict[str, list[str]]:
    """The cases that are shown wrongly anywhere, and how."""
    seen = {case: [place[unmarked(case)] for place in shown] for case in cases}
    return {case: texts for case, texts in seen.items() if any(wrong(case, t) for t in texts)}


# -- one run of an agent that quotes every case ----------------------------------------------------


class Quoting(Agent):
    """Intake for these tests: returns what it was given as the items its result misses, or fails with it."""

    info: ClassVar[AgentInfo] = AgentInfo(
        name="intake",
        title="Intake (canary double)",
        job="Quotes the texts of a test.",
        access=Access.MAILBOX_OR_UPLOAD,
        pricing="n/a",
        consumes=("document.received",),
    )

    def __init__(self, texts: list[str], *, fail: bool = False) -> None:
        self._texts, self._fail = texts, fail

    def handle(self, ctx: AgentContext, payload: Payload) -> AgentResult:
        if self._fail:
            raise RuntimeError("could not read " + " / ".join(self._texts))
        return AgentResult(
            outcome=Outcome.UNKNOWN, summary="could not read " + self._texts[0][:1000], missing=self._texts
        )


def seed(h: Harness) -> None:
    h.seed_tenant(FIRM, "Canary firm")
    h.seed_client(FIRM, CLIENT, "Canary client", "in", None)


def run_quoting(h: Harness, agent: Quoting) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run ``agent`` on one document; return the task as the API shows it, and its last audit entry's data."""
    document = {
        "client_id": CLIENT,
        "source": "email",
        "filename": "form16.pdf",
        "content_type": "application/pdf",
        "sha256": "a" * 64,
    }
    queued = h.submit(FIRM, "document.received", document)
    assert queued.status_code == 202, queued.text
    task_id = queued.json()["id"]
    worker = Orchestrator(h.factory, h.settings, agents={**AGENTS, "intake": agent}, worker_id="canary")
    assert worker.run_once() == task_id
    _, _, subject, data = audit_rows(h)[-1]
    assert subject == task_id
    return h.task(FIRM, task_id), json.loads(data)


@pytest.fixture(scope="module")
def shown(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, str], dict[str, str]]:
    """Each text as the task shows it, and as the audit log holds it."""
    settings = make_settings(tmp_path_factory.mktemp("quoted"))
    empty_database(settings.database_url)
    texts = [unmarked(case) for case in ALL]
    assert len(set(texts)) == len(texts)
    with TestClient(create_app(settings)) as api:
        h = Harness(api=api, settings=settings)
        seed(h)
        task, audited = run_quoting(h, Quoting(texts))
        h.factory.kw["bind"].dispose()
    on_screen, in_audit = task["result"]["missing"], audited["missing"]
    assert len(on_screen) == len(in_audit) == len(texts)
    return dict(zip(texts, on_screen, strict=True)), dict(zip(texts, in_audit, strict=True))


Shown = tuple[dict[str, str], dict[str, str]]


@pytest.mark.parametrize("form", BANK_WORDS)
def test_bank_number_after_any_word_that_calls_it_one(shown: Shown, form: str) -> None:
    """Source: the user's decision of 2026-12-23 (ISS-0068, USER DECISION, item 3) and CLAUDE.md "Data
    protection"; wording: module docstring. Rule 1: masked in the task and in the audit log, in every form
    such a number is written in, and the text around it is kept."""
    assert faults(BANK_WORDS[form], *shown) == {}


@pytest.mark.parametrize("sign", SPACES_AND_DASHES)
def test_number_grouped_with_another_space_or_dash_is_masked(shown: Shown, sign: str) -> None:
    """Source: CLAUDE.md "Data protection" and ISS-0071, "actual" 3: copying from a PDF, a web page or Word
    gives these. Rule 3: an Aadhaar number, a TFN and a bank number are the same number with them."""
    assert faults(SPACES_AND_DASHES[sign], *shown) == {}


@pytest.mark.parametrize("word", JOINED)
def test_number_joined_to_the_word_that_names_it_is_masked(shown: Shown, word: str) -> None:
    """Source: CLAUDE.md "Data protection" and ISS-0071, "actual" 4. Rule 4."""
    assert faults(JOINED[word], *shown) == {}


@pytest.mark.parametrize("kind", WRONGLY_MASKED_TODAY)
def test_date_amount_or_id_after_an_account_word_is_readable(shown: Shown, kind: str) -> None:
    """Source: app/masking.py ("keep ordinary amounts readable") and ISS-0071, "actual", last paragraph.
    Rule 5: the same function decides what is stored, so a figure lost here is lost for good."""
    assert faults(WRONGLY_MASKED_TODAY[kind], *shown) == {}


@pytest.mark.parametrize("kind", READABLE)
def test_text_about_accounts_stays_readable(shown: Shown, kind: str) -> None:
    """Source: ISS-0071, "expected" and STAYS READABLE; for a GSTIN and an ABN the user's decision of
    2026-12-23 (ISS-0068, item 2). Rule 5: none of it is changed, in the task or in the audit log."""
    assert faults(READABLE[kind], *shown) == {}


# -- the other doors -------------------------------------------------------------------------------


def test_agent_summary_and_error_are_masked(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and "Canary tests"; the user's decision, "for every use of the
    masker". Rules 1, 3, 4 and 5 in the ``summary`` and the ``error`` of a task, and in their audit entries."""
    seed(harness)
    summary = "account_no=«001234567301» and TFN «876\u00a0543\u00a0359» for the account 2026-09-01"
    task, audited = run_quoting(harness, Quoting([unmarked(summary)]))
    for place in (task["summary"], task["result"]["summary"], audited["summary"]):
        assert not wrong("could not read " + summary, place), place
    error = "accountNumber: «001234567302» and PAN«ZZZPH3008Q» for the account 2026-09-01"
    task, audited = run_quoting(harness, Quoting([unmarked(error)], fail=True))
    for place in (task["error"], audited["error"]):
        assert not wrong("could not read " + error, place[place.index("could not read") :]), place


def test_reason_of_a_withdrawal_is_masked(harness: Harness) -> None:
    """Source: README "Withdrawing a document" (PAN, Aadhaar, TFN and bank numbers "in the reason are masked
    before it is stored") and the user's decision of 2026-12-23. Rules 1, 3, 4 and 5 in the answer, the list
    of documents and the audit log."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    document_id = upload_as(harness, firm.partner, firm.client_id, "note.txt", b"a synthetic note")
    reason = (
        "Wrong client: shows Acc. No. «50100123456311» (account_no=«123312»), Aadhaar «2345\u00a06789\u00a00294»"
        " and form16«ZZZPJ3009Q»; the account 2026-09-01 is the right one, paid on account, 120000"
    )
    answer = withdraw_ok(harness, firm.partner, firm.client_id, document_id, unmarked(reason))
    listed = harness.api.get(f"/api/clients/{firm.client_id}/documents", headers=firm.partner.auth).json()
    _, action, _, data = audit_rows(harness)[-1]
    assert action == "document.withdrawn"
    places = (answer["withdrawn"], listed[0]["withdrawn"], json.loads(data))
    assert [p["reason"] for p in places if wrong(reason, p["reason"])] == []


def test_name_of_an_uploaded_file_is_masked(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-23. Rules 1, 3, 4 and 5 in the
    name that the upload, the list of documents and Intake's task show; the audit log has no number either."""
    seed(harness)
    names = [
        "A-c No. «001234567321».pdf",
        "acct_no_«123322»_v2.pdf",
        "TFN «876\u202f543\u202f375».pdf",
        "Form16«ZZZPK3010Q»2026-27.pdf",
        "statement%20account%3D«001234567323»%26page.pdf",
        "Aadhaar%20«2345%C2%A06789%C2%A00304».pdf",
        "account_2026-09-01.csv",
        "HDFC%20account 2026-27.csv",
    ]
    uploads = [
        upload_ok(harness, FIRM, CLIENT, unmarked(n), f"file {i}".encode()) for i, n in enumerate(names)
    ]
    listed = harness.api.get(f"/api/clients/{CLIENT}/documents", headers=harness.headers(FIRM)).json()
    by_id = {d["document_id"]: d["filename"] for d in listed}
    shown = {n: [up["filename"], by_id[up["document_id"]]] for n, up in zip(names, uploads, strict=True)}
    found = {name: places for name, places in shown.items() if any(wrong(name, p) for p in places)}
    assert found == {}
    numbers = tuple(number for name in names for number in _MARKED.findall(name))
    tasks = json.dumps([harness.task(FIRM, up["task_id"]) for up in uploads])
    assert leaks(tasks, numbers) == []
    assert leaks("\n".join(" ".join(row) for row in audit_rows(harness)), numbers) == []


# -- client profiles (rule 2) ----------------------------------------------------------------------

NAMED_FACTS: dict[str, dict[str, Any]] = {
    "bank-text": {
        "bank_account": "«001234567401»",
        "account_no": "«123402»",
        "acct": "«0012 3456 7403»",
        "beneficiary_ac_no": "«50100123456404»",
        "bsb": "«062-405»",
    },
    "bank-number": {
        "loan_account": 1234567411,
        "acc_number": 123412,
        "savings_account_number": 50100123456413,
    },
    "several-accounts": {
        "bank_accounts": ["«001234567421»", 1234567422, "«0012-3456-7423»"],
        "bank_account_1": "«001234567424»",
        "bank_account_2": 1234567425,
    },
    "name-or-value-says-more": {
        "bank_account_zzz": "«50100123456431»",
        "account_no_savings": 1234567432,
        "refund_account": "ZZZ Bank, Kochi, «001234567433», IFSC ZZZZ0001234",
    },
    "tfn-number": {"tfn": 876543383, "director_tfn": 876543391, "tax_file_number": 876543403},
    "aadhaar-number": {
        "aadhaar": 234567890315,
        "karta_aadhaar_no": 234567890327,
        "uid": 234567890336,
        "aadhar_no": 234567890410,
    },
    "as-before": {"tfn_text": "«876 543 438»", "aadhaar_text": "«2345 6789 0343»", "pan": "«ZZZPL3011Q»"},
}

# Facts that only look like one: the audit log has them exactly as they were entered.
OTHER_FACTS: dict[str, Any] = {
    "turnover_last_year": 876543446,  # would pass for a TFN
    "receipts_last_year": 234567890358,  # would pass for an Aadhaar number
    "accounts_receivable": 12000000,
    "xero_bank_account": "090",
    "account_code": "404100",
    "bank_account_opened": "2026-09-01",
    "bank_account_count": 2,
    "has_bank_account": True,
    "bank_account_note": None,
    "tally_bank_ledger": "ZZZ Bank Current Account",
    "membership_number": "12345678",
    "abn": 11900000017,
    "gstin": "29ZZZCK0001A1ZQ",
    "ifsc": "ZZZZ0001234",
    "gst_scheme": "monthly",
}

# An identifier in the name of a fact.
NUMBERS_IN_NAMES = {
    "«zzzpm3012q»": "holder",
    "tfn_«876543454»": "director",
    "aadhaar«234567890362»": "karta",
    "account_«001234567441»": "current",
}
# Two of them that are the same once they are masked.
SAME_ONCE_MASKED = {"zzzpn3013q": "wife", "zzzpp3013q": "husband"}


def _entered(marked: Any) -> Any:
    """A fact as it is sent: without the marks."""
    if isinstance(marked, list):
        return [_entered(item) for item in marked]
    return unmarked(marked) if isinstance(marked, str) else marked


PROFILE: dict[str, Any] = {
    **{name: _entered(fact) for facts in NAMED_FACTS.values() for name, fact in facts.items()},
    **OTHER_FACTS,
    **{unmarked(name): value for name, value in NUMBERS_IN_NAMES.items()},
    **SAME_ONCE_MASKED,
}


@dataclass(frozen=True)
class Recorded:
    """What is left of a profile after ``PUT /api/clients/{id}/profile``."""

    answer: dict[str, Any]
    stored: dict[str, Any]  # what every later run reads
    audited: dict[str, Any]
    chain_verifies: bool


@pytest.fixture(scope="module")
def recorded(tmp_path_factory: pytest.TempPathFactory) -> Recorded:
    settings = make_settings(tmp_path_factory.mktemp("profile"))
    empty_database(settings.database_url)
    with TestClient(create_app(settings)) as api:
        h = Harness(api=api, settings=settings)
        seed(h)
        answer = h.put_profile(FIRM, CLIENT, PROFILE)
        assert answer.status_code == 200, answer.text
        _, action, _, data = audit_rows(h)[-1]
        assert action == "client.profile_set"
        with read_only_connection(settings.database_url) as conn:
            stored = conn.execute(text("SELECT CAST(facts AS TEXT) FROM client_profiles")).scalar_one()
        chain = h.api.get("/api/audit/verify", headers=h.headers(FIRM)).json()
        h.factory.kw["bind"].dispose()
    return Recorded(answer.json()["profile"], json.loads(stored), json.loads(data)["profile"], chain["ok"])


def _wrong_fact(marked: Any, audited: Any) -> bool:
    """Whether the audit log shows a named number wrongly: in place of a JSON number stands text too."""
    if isinstance(marked, list):
        return (
            not isinstance(audited, list)
            or len(audited) != len(marked)
            or any(map(_wrong_fact, marked, audited))
        )
    return not isinstance(audited, str) or wrong(
        marked if isinstance(marked, str) else f"«{marked}»", audited
    )


@pytest.mark.parametrize("facts", NAMED_FACTS)
def test_number_in_a_client_profile_is_masked_in_the_audit_log(recorded: Recorded, facts: str) -> None:
    """Source: CLAUDE.md "Data protection" ("never sent to logs") and "Audit trail" (exported for peer
    review); ISS-0071, "actual" 2. Rule 2: the name of the fact says what its value is, as text, as a JSON
    number and in a list."""
    seen = {name: recorded.audited.get(name) for name in NAMED_FACTS[facts]}
    assert {
        name: seen[name] for name, fact in NAMED_FACTS[facts].items() if _wrong_fact(fact, seen[name])
    } == {}


def test_other_facts_of_a_profile_are_audited_as_entered(recorded: Recorded) -> None:
    """Source: CLAUDE.md "Audit trail" (what was decided on must be in it) and ISS-0071, STAYS READABLE. Rule 2:
    a figure, a date, a code, a public number and a yes or no keep their value and their type, also where a
    JSON number would pass for a TFN."""
    seen = {name: recorded.audited.get(name, "<absent>") for name in OTHER_FACTS}
    assert {n: v for n, v in seen.items() if repr(v) != repr(OTHER_FACTS[n])} == {}


def test_identifier_in_the_name_of_a_fact_is_masked_in_the_audit_log(recorded: Recorded) -> None:
    """Source: CLAUDE.md "Data protection"; ISS-0071, "actual" 2 (a PAN as the name itself). Rule 2; what was
    recorded under the name is kept."""
    names = {value: name for name, value in recorded.audited.items() if isinstance(value, str)}
    seen = {name: names.get(value, "<absent>") for name, value in NUMBERS_IN_NAMES.items()}
    assert {name: shown for name, shown in seen.items() if wrong(name, shown)} == {}


def test_facts_whose_names_are_the_same_once_masked_are_both_audited(recorded: Recorded) -> None:
    """Source: CLAUDE.md "Audit trail" (append-only: what is dropped here is lost). Rule 2: a client with two
    PANs as names, whose masks are the same, has two entries, and neither shows more than a mask does."""
    left = {n: v for n, v in recorded.audited.items() if v in SAME_ONCE_MASKED.values()}
    assert sorted(left.values()) == sorted(SAME_ONCE_MASKED.values())
    assert [name for name in SAME_ONCE_MASKED if any(name[:-4] in shown.lower() for shown in left)] == []
    assert len(recorded.audited) == len(PROFILE)
    assert recorded.chain_verifies


def test_the_profile_itself_stays_as_entered(recorded: Recorded) -> None:
    """Source: CLAUDE.md "Data protection" ("unless the task needs them") and ``PUT
    /api/clients/{id}/profile`` as it is. Rule 2: the firm reads back exactly what it entered, and so does
    every later run; only the audit log is masked."""
    assert json.dumps(recorded.answer, sort_keys=True) == json.dumps(PROFILE, sort_keys=True)
    assert json.dumps(recorded.stored, sort_keys=True) == json.dumps(PROFILE, sort_keys=True)


# -- the log of a real server ----------------------------------------------------------------------


def _address(case: str, rest: str, *identifiers: str) -> Asked:
    return Asked(case, f"/api/clients/{case}{rest}", identifiers)


ADDRESSES = [
    _address("account", "/documents?account=001234567501&page=2", "001234567501"),
    _address("account_no", "/documents?bank_account_no=50100123456502", "50100123456502"),
    _address("account-number", "/documents?accountNumber=123503&page=2", "123503"),
    _address("a-c-equals", "/documents?q=A%2Fc+No.%3D001234567504", "001234567504"),
    _address("json", "/documents?q=%7B%22account_no%22%3A%22001234567505%22%7D", "001234567505"),
    _address("no-break-space", "/2345%C2%A06789%C2%A00370", "2345 6789 0370"),
    _address("narrow-space", "/documents?q=876%e2%80%af543%e2%80%af462", "876 543 462"),
    _address("hyphen-and-dash", "/documents?q=876%E2%80%91543%E2%80%93470", "876 543 470"),
    _address("encoded-twice", "/documents?q=2345%25C2%25A06789%25C2%25A00389", "2345 6789 0389"),
    _address(
        "spaces-in-account", "/documents?q=A%2Fc%C2%A0No.%C2%A00012%C2%A03456%C2%A07506", "0012 3456 7506"
    ),
    _address("joined-pan", "/form16ZZZPQ3014Q.pdf", "ZZZPQ3014Q"),
    _address("joined-tfn", "/documents?q=TFN876543489", "876543489"),
]
ORDINARY = [
    _address("dates", "/documents?account=2026-09-01&to=2026-09-30"),
    _address("code", "/documents?account_code=404100&page=2"),
    _address("id-of-account", "/documents?account=12345678-1234-4abc-8abc-123456789abc"),
    _address("invoice", "/documents?q=INV876543497%20of%202026-27"),
    _address("abn", "/documents?q=ABN%C2%A011%C2%A0900%C2%A0000%C2%A0017"),
]


def _probe(name: str, quoted: str, *identifiers: str) -> Asked:
    return Asked(name, f"/probe/{name}", identifiers, "POST", {"text": quoted})


ERRORS = [
    _probe(
        "in_message",
        '{"account_no": "001234567511"} PANZZZPR3015Q TFN 876\u2011543\u2011509',
        "001234567511",
        "ZZZPR3015Q",
        "876 543 509",
    ),
    _probe(
        "in_quoted_data",
        "A/c No.\n001234567512 Aadhaar 2345\u00a06789\u00a00391",
        "001234567512",
        "2345 6789 0391",
    ),
]


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Served:
    """``python -m app serve`` with the routes of tests/log_probe.py, and all it wrote."""
    directory = tmp_path_factory.mktemp("serve")
    settings = make_settings(directory)
    new_database(settings, FIRM)
    return serve(SERVE_WITH_PROBES, settings, directory, [*ORDINARY, *ADDRESSES, *ERRORS])


@pytest.mark.parametrize("asked", [*ADDRESSES, *ERRORS], ids=lambda a: a.case)
def test_number_never_reaches_the_log_of_the_server(served: Served, asked: Asked) -> None:
    """Source: CLAUDE.md "Data protection" ("never sent to logs") and tests/canaries/test_server_log.py, rule
    2. Rules 1, 3 and 4 in the address of a request, percent-encoded or not, and in an unexpected error,
    which quotes data. What was asked is still in the log."""
    assert "/".join(asked.target.split("?")[0].split("/")[:4]) in served.log
    assert leaks(served.log, asked.identifiers) == []


def test_address_with_an_ordinary_account_word_is_logged_as_it_came(served: Served) -> None:
    """Source: tests/canaries/test_server_log.py, rule 3 (a log is kept to be read). Rule 5."""
    lines = [f'"GET {asked.target} HTTP/1.1" {served.answers[asked.case]}' for asked in ORDINARY]
    assert [line for line in lines if line not in served.log] == []


# -- long texts ------------------------------------------------------------------------------------

# How long a text is, and the seconds of computing it may take. The longest address uvicorn accepts is 65535 bytes;
# the short ones come first, so that a pattern that is far too slow fails here instead of running for hours.
CPU_SECONDS = {500: 1.0, 8_000: 2.0, 65_000: 10.0}
REPEATED = (" ", "_", "no ", "account ", "a/c ", "acc ", '="', "12 ", "1-", "\u00a0", "%C2%A0", r"\xa0")


def test_long_text_does_not_hold_up_the_server(harness: Harness) -> None:
    """Source: https://cwe.mitre.org/data/definitions/1333.html (inefficient regular expression complexity): anyone
    who reaches the port chooses the address that is logged. The time to mask a text grows with its
    length, not with its square. Counted is the time this process computes, which other work on the computer
    hardly changes: about a tenth of a second for the longest text."""
    seed(harness)
    for length, allowed in CPU_SECONDS.items():
        for part in REPEATED:
            long_text = f"/?q=account{part * (length // len(part))}z"
            start = time.process_time()
            task, _ = run_quoting(harness, Quoting([long_text]))
            assert time.process_time() - start < allowed, f"{part!r} repeated to {length} characters"
            assert len(task["result"]["missing"][0]) > length // 2
