"""Identifiers are masked however people write them, and ordinary text is not (ISS-0071, ISS-0077, ISS-0078,
ISS-0084, ISS-0085, ISS-0087, ISS-0089, ISS-0092).

Sources: CLAUDE.md "Data protection" (PAN, Aadhaar, TFN and bank numbers "masked in the UI and never sent to
logs, alerts or model prompts") and "Canary tests"; the user's decisions of 2026-12-23 (ISS-0068: more words
announce a bank number, for every use of the masker; a GSTIN stays readable, though it holds its owner's PAN;
names and other words may stay), of 2026-12-24 (ISS-0071: the rulings below) and of 2026-12-25 (ISS-0071: an ABN
directly after an account word is masked; ISS-0078: an ACN stays readable after "ACN"; ISS-0084: the account number
behind a BSB; ISS-0085: "_" between the groups of a number, only after the word that names it; ISS-0087: ":" and another
figure behind that account number, more signs and longer names before a number with "_"), of 2026-12-26 (ISS-0089: an
amount with commas or a date is no part of the number before it) and of 2026-12-30 (ISS-0092: in the audit log its
comma may be one of a list). It goes on from
tests/canaries/test_server_log.py, rule 2: how a number is written does not matter. What bank wording was checked is
under "Wording" below.

THE CONTRACT, for whatever is masked before it is stored, shown or logged: agents' summaries, errors and
``missing``, reasons and notes, file names, the audit log, the server's and the worker's log.

1. **Words that call a number a bank number.** Capitals do not matter.

   Account words: ``account``, ``a/c``, ``acct``, ``BSB``; also at the end of a longer name (``bank_account``,
   ``bankAccount``); and ``bank accounts``, the plural only with "bank". Short words: ``acc``, ``ac``, which mean
   other things too. ``A-c`` and ``A_c``: "A/c" in a file name, which cannot hold a "/".
   Number words: ``no``, ``nos``, ``no's``, ``num``, ``number``, ``numbers``, ``#``, with or without a dot. They
   follow the account word directly or after spaces, ".", "_" or "-" (``Acc. No.``, ``account_no``,
   ``accountNumber``).

   | before the number | masked from |
   |---|---|
   | (a) any account word, short word, ``A-c`` or ``A_c`` with a number word, then any signs | 6 digits |
   | (b) an account word alone, then nothing, a space, ":", "-", "=" or "_" | 6 digits |
   | (b) a short word alone, then ":" or "=" | 6 digits |
   | (b) ``BSB`` alone, then any signs | 6 digits |
   | (c) an account word or a short word alone, then any other signs, or a short word and a space | 8 digits |

   Signs: spaces and line breaks, as many as there are; ``: ; = , . # - _ ( [ ] | > *`` and quotes, also several
   (``":"``, ``:-``); the word "is". In (b), quotes, "]" and "*" may stand around ":" and "=" (JSON,
   ``[account] =>``, ``**Account:**``), and a count from 1 to 99 before them (``bank_account_2: ...``); ``=>`` counts
   as "=". A "*" directly at the word, as in Markdown, is as if it were not there (``**Account** 0012...``); with a
   space on both sides it is one of the other signs of (c). It says nothing by itself: a number after "*" and no such
   word stays as it is. The rest of the text stays as it is.

   **The account number behind a BSB** (ISS-0084, ISS-0087). When ``BSB`` and the BSB, six digits (``062-000``,
   ``062 000``, ``062000``), stand as in (a) or (b), the next number is masked too, from 5 to 10 digits, in one piece or in
   groups with a space or a dash. When more than ten digits stand there with nothing but spaces and dashes between,
   the first group alone counts: with 5 to 10 digits it is masked, and what follows it, a balance say, stays as it is
   or is masked by a rule of its own ("062-000, 12345678 1200"). Between the two stands one of ``,`` ``/`` ``;`` ``:``
   ``|``, a tab or a line break, with any spaces and line breaks around it. ``BSB`` may be joined to one account or
   short word, by a space, a sign, "and" or "&" (``BSB/Account:``, ``BSB-Acc:``, "BSB Acc", "BSB and account
   number:"). Both are masked, each by itself, also the BSB where a short word stands between ("BSB Acc 062-000 /
   123456"), and what stands between them stays.
   In the audit log the name of a fact is such a word before its value (rule 2: ``refund_bsb``, ``bsb_account``).
   Readable there: the forms of rule 6, an ABN, a number of 11 digits or more in one piece (whole, not cut to ten), more
   than ten digits whose first group has fewer than 5 ("1234 5678 1200"), fewer than 5 digits, a second BSB (``062-000``),
   and whatever a word or another sign separates ("INV 1234567", "$250000").
   And as the user decided before: "BSB (062-000) 12345678", and every pair without the word ("062-000 12345678").

   **A figure behind the number** (ISS-0089), here and in rule 2, is no part of it. It stays whole, and the digits before
   it are judged by themselves: a bank number if they are as many as asked for above, else they stay readable, as a ledger
   code does ("account 4010 12,000.50"). Figures are the forms of rule 6, the day before a month's name among them, and
   amounts with commas, with or without cents: in threes or as in India (1,200; 12,345,678; 1,00,000), never with a 0 first.
   Only spaces stand between the two, or a dash with a space beside it, such as a minus sign ("4010 -12,000.50").
   But the comma may be one of a list, and the figure's first digits the last ones of the number ("12 345 678,200.50" in a
   CSV file). So before an amount with commas:
   - several groups with spaces between that have too few digits together ("12 345") are read with the digits up to its
     first comma, and masked if those are enough. One group is a code, also with a dash in it ("4-1010", as in MYOB), but
     not directly behind a BSB, where no code is written: there it is read so too ("BSB 062-000, 1234 567,200.50");
   - of several groups with enough digits none is shown ("123 456 789,200.50": 789 is what the amount shows already);
   - ``BSB`` takes its six digits first ("BSB 062 000,123 456").
   The cost, accepted by the user: after an account word a number of six to eight digits in two groups, the first of 3 to 5
   (to 7 where the table asks for 8), stays readable with an amount directly behind it ("account 1234 567,200.50").
   After a dash alone ("12345678-1,200.50") the figure stays whole where enough digits stand before it. Fewer, and a date of
   digits and dashes only ("12345678-2026-09-15"), are read with it as one number.

2. **Client profiles, and any other data in the audit log.** The name of a fact counts as the word before its
   value, also for a JSON number and for each value of a list. There is less doubt here than in a sentence, so
   the words of rule 1 count anywhere in the name (``bank_account_zzz``, also ``account_code``), and any number of
   8 digits or more in the value is masked, wherever it stands there. The comma of an amount is one of a list there if
   the amount's last three digits have 8 or more with those behind it (spaces or dashes between), and those behind it
   alone have fewer: "063 123,456 789 012" is a BSB and an account number (ISS-0092). The cost, accepted by the user:
   an amount before five to seven more digits is lost, and mostly a ledger code before it too ("4010 12,000 123 45").
   A JSON number is also masked when the name has ``tfn``, ``tax_file_number``, ``aadhaar``, ``aadhar`` or ``uid`` in
   it and it is one. Any other JSON number stays a number.
   In place of a number stands the masked text, as in a sentence. An identifier in a name is masked too. If two
   names become the same, both entries stay, told apart in any way that shows no more of the number.
   Only the audit log: the profile the firm stored and reads back stays exactly as it was entered.

3. **Spaces and dashes.** Between the groups of an Aadhaar number, a TFN or a bank number, and between a word and
   its number, any space (no-break, narrow, thin, figure ...) and any dash (hyphen, non-breaking hyphen, figure,
   en, minus ...) count as the plain ones do; between the groups of an Aadhaar number or a TFN also two spaces.
   The same when they are percent-encoded (``%C2%A0``) or written as quoted data has them (``\\xa0``, ``\\u202f``).
   An ABN written so stays readable.

   **"_"** (ISS-0085, ISS-0087) counts as a dash between the groups of an Aadhaar number or a TFN only directly after the
   name of it: ``Aadhaar``, ``Aadhar``, ``UID``, ``TFN``, ``Aadhaar card``, ``Aadhar card`` or ``tax file number`` (``no``, ``num``),
   the last three also with "_", "-" or nothing between their words (``tax_file_number``, ``TaxFileNo``, ``AadhaarCard``);
   also at the end of a longer name (``director_tfn``; "guid" is another word). Between the name and the number may stand
   nothing or signs, as many as there are (spaces, ``_ - : = # . , * > ( ) [ ] { }`` and quotes), and one "no", "num" or "number"
   among them. Each gap may be "_", a space or a dash ("876_549-021"). In the audit log the name of a
   fact is such a word before its value (rule 2), and an identifier written so in a name is masked too.
   There the check digits alone decide: with a wrong one the digits stay readable, with the right ones they are
   masked, also when they look like a date and a time (``UID_2026_0915_1200``; rule 6: a number can begin with a
   year). Without the name, with a part of it (``tax_file_876_549_143.pdf``, "UID card"), or with another word between
   (``TFN_ZZZ_876_549_143.pdf``, "TFN (AU) ..."), "_" stays what it is in the name of
   a file: ``ZZZ_876_543_202.pdf`` and ``scan_2026_0915_1200.pdf`` stay readable, whatever their digits.

4. **Joined to the word that names it:** a PAN directly after ``PAN`` or ``Form16`` (``Form16A``), an Aadhaar number or a
   TFN after any of its names in rule 3 (``TaxFileNumber876543202``); and a PAN with a year (20xx) directly behind.

5. **What stays readable,** also after a word of rule 1 or 2:
   dates (2026-09-01, 01-09-2026), months (2026-09), financial years (2026-27, 2026-2027, 2026–27); amounts with
   two decimals (120000.50); ids and hashes (UUID, 32 or 64 hexadecimal digits); numbers with fewer digits than the
   table says, such as ledger codes; and whatever another word separates from the account word: ``account_code``,
   ``AccountID``, "Accounts receivable 120000", "a/c payee 500000". Everywhere: GSTINs, IFSCs, invoice
   numbers, names of banks, and digits joined to any other word (``INV876543367``). A number of nine or twelve
   digits that stands alone and has the check digits of a TFN or an Aadhaar number is masked, as today.
   An ABN stays readable everywhere but directly after a word of rule 1 and in a fact named for a bank account (rule
   2): there it is masked like any other number.

6. **What stands beside a number does not decide whether it is masked,** neither before it nor behind it, also with
   nothing but a space or a dash between.

   Complete in themselves are the forms of this table. Their digits are no part of a number beside them, and they
   stay readable there:

   | | |
   |---|---|
   | dates | 2026-09-15, 2026/09/15, 15-09-2026, 15/09/2026, 5/9/2026, 15.09.2026; 15/09/26, 15-09-26, 15.09.26; 15/09 |
   | with the month's name | 15 Sep 2026, 15 Sep 26, 15-Sep-26, Sep-26, September 2026 |
   | months | 2026-09, 09/2026, 09-2026 |
   | financial years | 2026-27, 2026–27, 2026/27, 2026-2027, FY 26-27, AY 2027-28 |
   | times | 10:30, 10:30:15 |
   | amounts with two decimals | 120000.50, 1,200.50 |

   Not so an amount with commas behind an Aadhaar number or a TFN: that is masked also where its last digits begin one
   ("876 543 202,500"). Nor a month or a financial year whose last two digits begin what follows, an amount with commas or
   decimals, a date or a time: "1234 2029-12,000.50" is a number and an amount, "1234 2029-12 Sep 2026" a number and a
   date, and rule 1 says what becomes of them ("2026-10,2026-11" are two months). And directly after its name (rule 3) an
   Aadhaar number with the right check digits is masked also where its last four begin a date, a month or a financial year
   ("UID: 2345 6789 2055-12"): the word is better evidence than the look of a date.

   *How much may be shown.* Of numbers side by side each shows at most its own last three or four digits. But digits
   in a row may also hold two numbers that overlap: in "2027 2345 6789 1077" the first twelve digits and the last twelve
   both have the check digits of an Aadhaar number, and in "102 876 543 036" the first nine and the last nine those of a
   TFN. Nothing tells which is meant, so all digits of both are hidden but the last three or four of the one that
   ends last. Digits that belong to no such number stay readable ("404 876 543 978": only the 404).
   *Behind a bank number* that a word names, an Aadhaar number, a TFN and a PAN are masked as anywhere else,
   however long the bank number is and in whatever groups; its digits are no part of an ABN either.
   *An ABN* beside any of this stays readable. It is eleven digits with the check digits of one, in one piece or in its
   groups (11 900 000 017), or in any groups directly after "ABN"; no other number is looked for that begins inside it.
   So where no date, time or the like explains the first two digits, two digits and a TFN that pass for an ABN stay
   readable: nothing tells them from one.

7. **An ACN,** the nine-digit public number of an Australian company, stays readable directly after ``ACN`` or
   ``A.C.N.``, also with ":", "no" or "no." between, when its own check digit is valid: the first eight digits times 8, 7,
   6, 5, 4, 3, 2 and 1, added up; the last digit of the sum taken from ten is the ninth (0 for ten). ASIC, Datastream
   Messages Specification 2.80 (2 August 2021), Appendix B, https://download.asic.gov.au/media/ftefncyp/messspec.pdf.
   Without the name, or with another ninth digit, it is masked if it passes for a TFN, as any nine digits.

RULINGS, where neither CLAUDE.md nor the user had settled it (reasons and measurements: ISS-0071, TEAM 1):
"account 120000", a whole number of 6 digits or more, stays masked as today: it cannot be told from an account
number. A BSB is masked after "BSB", as today. 8 digits for (c): "paid on account, 120000", "AC 230000 units".
The user accepted these on 2026-12-24.

RULINGS on rules 1, 6 and 7 (2026-12-25; reasons and measurements: ISS-0077 and ISS-0078, TEAM 1):
Numbers that overlap are both hidden, though one of them is mostly chance and digits beside a TFN are lost with it.
A year on its own (2027), a date with nothing but spaces (15 09 2026) and a compact one (20260915) are digits like
any others: an Aadhaar number can begin with them. "2026-2027-4504" with dashes throughout is an Aadhaar number.
Eleven digits in other groups than an ABN has ("52 876543131", "20260112 876 543 158") are no ABN without that word.
An ABN and an ACN keep all their digits where a TFN could begin inside them ("ABN 85 900 000 068 101 George Street").

RULINGS on "_" and on the number behind a BSB (2026-12-25; ISS-0085 and ISS-0084, TEAM 1): a date and a time after
"Aadhaar", "UID" or "TFN" is masked when it has the check digits, about one in ten: a word that names the number is
better evidence than the look of a date. "BSB and account number:" counts as ``BSB`` before the pair, since that is
how forms ask for the two. The user accepted that a whole amount directly behind such a BSB loses digits ("BSB
062-000, 250000"), and behind ":" it does too. ISS-0087: of a mobile number there ("61412 345 678") the first group is
masked, as nothing tells it from an account number and a balance. A longer name counts joined to the number as well (rule
4), as the short ones do: the check digits decide.

RULINGS on a figure behind a number (2026-12-26; reasons and measurements: ISS-0089, TEAM 1): the exception for groups is
for amounts only, as a list has no "/", ":" or month between its fields; a dash with a space beside it counts as a space,
since a "-" there is a minus sign or stands between two things, and no account number is grouped so.

NOT COVERED, and not tested: a bank number with no such word before it, with other words or a date between ("A/c with
ZZZ Bank 0012..."), the second of two ("from A/c 0012... to 0013..."), or with letters in it; in the audit log one of
more than ten digits behind the comma of a list ("063 123,456 789 012 345": the BSB and the first three stay); an
Aadhaar number or a TFN with letters or cents joined behind it ("TFN 876 543 202abc"); the number after an IFSC, which
in Indian statements is often the reference of a UPI payment; a compact date (20260901) after a word, which is masked;
a "%" directly before a number whose first two digits read as an encoded character with it ("%12345678"). Digits
behind a number or a code that nothing tells from its own, and that are read with it: a whole amount ("account 4010
1200"), "15 Sep" without a year, "15th Sep 2026", "15 09 2026", "12%"; and a month before a field of a CSV file
("account 2026-10,250"). Two joined texts that change when they are masked again: an ACN directly behind the digits
shown of a masked number ("account 12345670700ACN 876 543 001"), and digits, a financial year and "BSB" ("account
952026/27BSB 062-000").
For rules 6 and 7: an Aadhaar number without its name whose last four digits begin a date, a month or a financial year
("2345 6789 2055-12"), which reads as eight digits and a month; "15 09 26" with nothing but spaces before a TFN; numbers written together without any sign between
(eighteen digits); groups with one space here and two there; whether the last digits of a number are shown when
another follows; whether a date or an amount whose own signs are percent-encoded (31%2F03%2F2027, 1%2C200) stays
readable beside a number;
"ACN number", ``acn_876543001`` and a fact named ``acn``; other nine-digit public numbers (ARBN).
For "_" in rule 3: ";", "|" and "/" between the name and the number; a bank number grouped with it
(``account_no_0012_3456_7201``), which has no check digits, so that nothing tells it from an account code and a date
(``account_4010_2026_0901.pdf``) or from a number and a period (``account_123456_2026_09.pdf``: only 123456 is
masked); a second number behind the first; a number behind a date that follows the word; "_" in an ABN or an ACN; two
number words after a short name ("TFN number no. 876_543_202"); two "_" in one gap, or a gap without a sign
(``TFN__876__543__202``, ``tax_file_number_876543_202``).
For the number behind a BSB in rule 1: a second pair; brackets or quotes between the two (``"062-000","12345678"``); more
than one sign (``062-000, / 12345678``, ":-"); a second BSB without its dash.

Forms of dates: "d/m/yyyy", "dd.mm.yyyy", "15 September 2026", and 2025–26 for a financial year (Australian Government
Style Manual, https://www.stylemanual.gov.au/grammar-punctuation-and-conventions/numbers-and-measurements/dates-and-time);
the others are those the product, bank statements and file names use.

Wording: "account no.", "Beneficiary A/c Number:", "Account number" (Kotak Mahindra Bank, RTGS/NEFT form,
https://www.kotak.bank.in/content/dam/Kotak/Customer-Service/Download-Forms/Personal-Banking/Remittance/rtgs-and-neft-form-semi-editable-23oct.pdf);
``BankAccountNo``, up to 20 characters (income-tax return schema,
https://schemas.liquid-technologies.com/ITR/2018/ITR-4/bankdetailtype.html); "BSB Number" 062-000, "Account Number" of 1
to 9, and both as one number (Westpac, https://paymentsplus.westpac.com.au/docs/file-formats/australian-payment-import-csv/);
an account code of five digits, "1-1234" (MYOB,
https://www.myob.com/au/support/myob-business/import-export/myob-business-importing-and-exporting-data-import-and-export-fields);
``BankAccountNumber`` "062-021-0000000" and account ``Code`` "999" (Xero, https://app.unpkg.com/xero-node@2.5.3/files/docs/Accounts.md).
"Acc" and "Ac" come from ISS-0071; no official form with them was found.

How: a number to be masked stands between « and » in the cases below, which are taken out before the text is used.
What is shown there is a mask with its last four characters at most; the text around it is the same. Marked numbers
side by side may share one mask, and digits that two numbers could share are marked as one number.
The bulk goes through one run of an agent and is read where a user reads it, in the task and in the audit log; the
other doors get a few cases of each rule, among them the log of ``python -m app serve``. Each number to be masked is
in one case only, so that a leak names its case. All are synthetic: a ZZZ prefix for a PAN, a GSTIN and an IFSC,
made-up numbers with valid check digits for Aadhaar, TFN and ACN, ABNs with the 9000000xx tail, made-up account
numbers.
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
from tests.m3_support import (
    IN_DATASET,
    PEOPLE_IN,
    audit_rows,
    edit,
    figures,
    get_return,
    india_draft,
    ok,
    seed_firm,
    upload_as,
    withdraw_ok,
)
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
    "markdown": [
        "**Account No.:** «001234567611» at ZZZ Bank",
        "**A/c No.** | «001234567612» |",
        "| **Account number** | «50100123456613» |",
        "- **BSB:** «062-614», **Acc:** «123614»",
        "*Account:* «123615»",
        "**Account** «123616»",
    ],
    "bracket-and-arrow": [
        "[account_number] => «001234567617»",
        "[account] => «123618»",
        "'account' => '«123619»'",
    ],
    "nos-with-an-apostrophe": ["a/c no's «001234567620» and others", "A/c No’s. «001234567621»"],
    "bsb-and-any-sign": ["BSB («062-622»)", "BSB, «062-623»", "BSB | «062624» |"],
    # an ABN is no exception there (it passes for one by chance once in 89 account numbers of eleven digits)
    "abn": ["account «79 900 000 009»", "A/c No. «74900000041»", "bank_account=«85 900 000 068»&page=2"],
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
    "longer-name": [
        "TaxFileNumber«876549553».pdf",
        "tax_file_no«876549561».pdf",
        "AadhaarCard«234567892310».jpg",
    ],
    "year-behind": ["«ZZZPF3006Q»2026-27.pdf", "form16_«ZZZPG3007Q»2026.pdf"],
    "aadhaar": ["AADHAAR«234567890256» on file", "aadhar«2345 6789 0260».pdf", "UID«234567890273»"],
    "tfn": ["TFN«876543332» on file", "tfn«876 543 340».pdf"],
}

# "_" between the groups, directly after the word that names the number (ISS-0085)
UNDERSCORES: dict[str, list[str]] = {
    "tfn-in-a-file-name": [
        "tfn_«876_549_005».pdf",
        "TFN«876_549_013».pdf",
        "TFN «876_549_021» ZZZ Pty Ltd.pdf",
        "director_tfn_«876_549_048»_signed.pdf",
        "tfn-«876_549_056»_2026_0915.pdf",
    ],
    "tfn-in-text": [
        "TFN: «876_549_064», as the client wrote",
        "TFN No. «876_549_072»",
        "tfn_no=«876_549_080»&page=2",
        "the TFN number «876_549_099» is wrong",
        '{"tfn": "«876_549_100»"}',
        "TFN #«876_549_119»",
    ],
    "aadhaar": [
        "aadhaar_«2345_6789_2001».pdf",
        "Aadhaar«2345_6789_2017»_front.jpg",
        "aadhar_no_«2345_6789_2038».pdf",
        "UID_«2345_6789_2040»",
        "customer_uid: «2345_6789_2055»",
        "AADHAAR No. «2345_6789_2064» seen",
        '{"aadhaar": "«2345_6789_2072»"}',
    ],
    "mixed-signs": [
        "TFN «876_549-127»",
        "TFN_«876 549_135».pdf",
        "tfn «876-549_143»",
        "Aadhaar «2345_6789 2086»",
        "uid-«2345-6789_2093».pdf",
    ],
    # an Aadhaar number can begin with a year, and the word says that it is one
    "looks-like-a-date-and-time": ["UID_«2026_0915_1007».pdf", "aadhaar «2026_0916_0908»"],
    # ISS-0087
    "brackets-and-other-signs": [
        "TFN («876_549_387»)",
        "TFN, «876_549_395», ZZZ Pty Ltd",
        "**TFN:** «876_549_407»",
        "TFN => «876_549_415»",
        "Aadhaar [«2345_6789_2212»]",
        "uid: {«2345_6789_2220»}",
        "<TFN>«876_549_423»</TFN>",
        '{"tfn": ["«876_549_431»"]}',
        "['aadhaar'] => ('«2345_6789_2231»')",
        "TFN No. («876_549_458»).pdf",
        "**Aadhaar** «2345_6789_2249»",
    ],
    "longer-name-in-a-file-name": [
        "tax_file_number_«876_549_466».pdf",
        "Tax-File-Number-«876_549_474».pdf",
        "director_tax_file_no_«876_549_482»_signed.pdf",
        "TaxFileNumber_«876_549_490».pdf",
        "Aadhaar_card_«2345_6789_2254».pdf",
        "aadhar-card-«2345_6789_2265»_front.jpg",
        "AadhaarCard«2345_6789_2277»_2026_0915.jpg",
    ],
    "longer-name-in-text": [
        "tax file number «876_549_502», as the client wrote",
        "Tax File No. «876_549_510»",
        "Tax File Number (TFN): «876_549_529»",
        "taxFileNumber=«876_549_537»&page=2",
        "Tax file num: «876_549_545»",
        "Aadhaar card «2345_6789_2283» seen",
        "Aadhar Card No.: «2345_6789_2296»",
        '{"aadhaarCard": "«2345_6789_2306»"}',
    ],
    # one number word more behind a name that ends with one (ISS-0089, asked for by the user)
    "a-second-number-word": ["tax file number no. «876_543_202»"],
}
# Readable today, and to stay so.
NO_IDENTIFIER_WITH_UNDERSCORES: dict[str, list[str]] = {
    # all of them have valid check digits
    "without-the-word": [
        "ZZZ_876_543_202.pdf",
        "876_549_151.pdf",
        "INV_876_549_178, invoice 876_549_186",
        "scan_2345_6789_2103.pdf",
        "scan_2026_0915_1200.pdf",
        "2026_0915_0904.csv",
        "bank_statement_2026_0915_1011.pdf",
    ],
    "another-word-between": [
        "TFN_ZZZ_876_549_194.pdf",
        "tfn declaration 876_549_206",
        "aadhaar_scan_2345_6789_2119.jpg",
        "uid of the file: 2026_0915_0915",
    ],
    "part-of-another-word": ["guid_2345_6789_2126", "fluid 2345_6789_2135"],
    "wrong-check-digits": [
        "TFN_876_549_006.pdf",
        "tfn: 876_549_014",
        "aadhaar_2345_6789_2002.pdf",
        "UID_2026_0915_0900.pdf",
        "tfn_2026_09_15.pdf",
        "TFN_2026_0915_1201.pdf",
    ],
    "account-and-a-period": [
        "account_«123756»_2026_09.pdf",
        "account_4010_2026_0901.pdf",
        "bank_account_2026_09_15.csv",
    ],
    # ISS-0087; all but those of the last list have valid check digits
    "a-part-of-the-longer-name": [
        "tax_file_876_549_588.pdf",
        "tax file 876_549_596",
        "file_number_876_549_608.pdf",
        "UID card 2345_6789_2323",
        "ZZZ_card_2345_6789_2334.jpg",
    ],
    "a-word-behind-the-name-or-the-sign": [
        "TFN (AU) 876_549_616",
        "tax_file_number_declaration_876_549_624.pdf",
        "Tax file number: see 876_549_632.pdf",
        "Aadhaar_card_front_2345_6789_2347.jpg",
        "Aadhaar card (back) 2345_6789_2352",
    ],
    "wrong-check-digits-behind-the-new-names-and-signs": [
        "TFN (876_549_015)",
        "TFN, 876_549_023",
        "tax_file_number_876_549_031.pdf",
        "tax_file_number_2026_09_15.pdf",
        "Aadhaar_card_2345_6789_2003.jpg",
        "Aadhaar_card_2026_0915_1202.jpg",
    ],
}

# -- the account number behind a BSB (rule 1, ISS-0084) ---------------------------------------------

BEHIND_A_BSB: dict[str, list[str]] = {
    "comma": [
        "BSB «062-701», «12345701»",
        "BSB: «062-702», «123702», ZZZ Pty Ltd",
        "bsb «062-703»,«12703»",
        "BSB No. «062 704», «1234 5704»",
        "BSB «062705», «1234567705» at ZZZ Bank",
    ],
    "slash": [
        "BSB «062-706» / «12345706»",
        "BSB «062-707»/«12345707»",
        "BSB Number: «062-708» / «1234-5708»",
    ],
    "semicolon-and-bar": [
        "BSB «062-709»; «12345709»",
        "BSB «062-710»;«123710»;ZZZ Pty Ltd",
        "BSB | «062-711» | «12345711» |",
        "BSB|«062-712»|«12345712»",
    ],
    "tab-and-line-break": [
        "BSB «062-713»\t«12345713»",
        "BSB: «062-714»\n«12345714»\nZZZ Pty Ltd",
        "BSB «062-715»\r\n«123715»",
        "BSB\n«062-716»,\n«12345716»",
        r"{'note': 'BSB «062-717»\t«12345717»'}",
        r"{'note': 'BSB: «062-718»\n«12345718»'}",
    ],
    "joined-to-an-account-word": [
        "BSB/Account: «062-719»/«12345719»",
        "BSB-Acc: «062-720», «12345720»",
        "BSB Acc «062-721» / «123721»",
        "BSB/Account No.: «062-722»; «12345722»",
        "BSB and account number: «062-723» / «12345723»",
        "BSB & Account: «062-724», «12345724»",
    ],
    # ISS-0087
    "colon": [
        "BSB «062-772»: «12345772»",
        "bsb «062773»:«123773»",
        "BSB No.: «062-774» : «1234 5774» at ZZZ Bank",
        "BSB/Account «062-775»: «12775», ZZZ Pty Ltd",
        "BSB «062-776»:\n«1234567776»",
    ],
    "another-figure-behind-it": [
        "BSB «062-777», «12345777» 1200",
        "BSB «062-778» / «123456778» 45",
        "BSB: «062-779»; «1234567779» 5 000 CR",
        "BSB «062-780», «12780» 1200 450",
        "BSB | «062-781» | «12345781»-1200 |",
        "BSB «062-782», «12345782»\u00a01200 closing",
        "BSB «062-783»: «123783» 120000",
        "BSB/Account: «062-784»\t«12345784» 250000 2026-09-15",
        "BSB «062-785», «12345785» 17 900 000 076",
        "BSB «062-786», «12345786» «876 549 640»",
    ],
}
# As it is today: the BSB is masked, what follows it is not.
NO_ACCOUNT_BEHIND_A_BSB: dict[str, list[str]] = {
    "date-or-time": [
        "BSB «062-725», 2026-09-15",
        "BSB «062-726» / 15/09/2026",
        "BSB «062-727»; 15.09.2026",
        "BSB «062-728», 2026-09",
        "BSB «062-729», 2026-27",
        "BSB «062-730», 2026-2027",
        "BSB «062-731» | 10:30:15 |",
    ],
    "amount-with-cents": [
        "BSB «062-732», 12345.50",
        "BSB «062-733» / 1,200.50",
        "BSB «062-734»\t120000.50",
        "BSB «062-735», $250000",
    ],
    "abn-or-longer": [
        "BSB «062-736», 11 900 000 017",
        "BSB «062-737» / 11900000017",
        "BSB «062-738»; 17-900-000-076",
        "BSB «062-739», 12345678901",
        "BSB «062-740», 1234 5678 9012",
    ],
    "second-bsb": ["BSB «062-741», 062-742 and 062-743", "BSB «062-744»/062-745"],
    "another-word-or-few-digits": [
        "BSB «062-746», INV 1234567",
        "BSB «062-747», INV1234567",
        "BSB «062-748», ref 12345748",
        "BSB «062-749», 4010",
        "the BSB register, 12345749",
        "account «123750», 12345750",
    ],
    # ISS-0087
    "behind-a-colon": [
        "BSB «062-787»: 2026-09-15",
        "BSB «062-788»: 10:30:15",
        "BSB «062-789»: 12345.50",
        "BSB «062-790»: $250000",
        "BSB «062-791»: 11 900 000 017",
        "BSB «062-792»: 12345678901",
        "BSB «062-793»: 062-742",
        "BSB «062-794»: 4010",
        "BSB «062-795»: INV 1234567",
        "BSB «062-796» at ZZZ Bank: 12345796",
        "062-755: 12345756",
    ],
    "no-group-of-five-to-ten-digits-first": [
        "BSB «062-797», 1234 5678 1200",
        "BSB «062-798», 12345678901 1200",
        "BSB «062-799»: 123456789012-1200",
        "BSB «062-800», 17 900 000 076 1200",
        "BSB «062-801», 11900000017 1200",
        "BSB «062-802», 062-743 12345802",
        "BSB «062-803», 4010 1200 450",
    ],
    # the user's decisions of 2026-12-23 and 2026-12-25: these two stay
    "in-brackets-or-without-the-word": [
        "BSB («062-751») 12345751",
        "062-752 12345752",
        "062-753, 12345753",
        "062-754/12345754",
    ],
}

# -- a figure behind an account number or a ledger code (rule 1, ISS-0089) ---------------------------

# Readable as a whole today: with the first digits of the figure there are more than ten, in groups of three or four.
IN_GROUPS_BEHIND_A_BSB_BEFORE_A_FIGURE: dict[str, list[str]] = {
    "amount-with-commas": [
        "BSB «062-817», «123 456 817» 200,000",
        "BSB «062-818»: «1234 5818» 250,000 CR",
        "BSB «062-819» / «1234 567 819» 10,00,000",
        "BSB/Account: «062-820»; «123 456 7820» 1,200",
        "BSB «062-821»\t«12 345 821»  45,300,750",
    ],
    "date": [
        "BSB «062-822», «123 456 822» 15 Sep 2026",
        "BSB «062-823»: «1234 56823» 15-Sep-26",
        "BSB | «062-824» | «1234 567 824» 15 September 2026 |",
    ],
    "after-a-dash": [
        "BSB «062-825», «123-456-825»-15-Sep-26.pdf",
        "BSB «062-826»: «123 456 826»-250,000",
    ],
}
# The figure is joined to the number or masked with it today.
FIGURE_BEHIND_A_NUMBER: dict[str, list[str]] = {
    "amount-with-commas": [
        "account «12345830» 1,200.50 CR",
        "A/c No. «001234567831» 1,25,000.00",
        "Acct: «1234 5832» 1,200",
        "a/c no «123833» 12,345,678",
        "BSB «062-834», «12345834» 1,200",
        "BSB «062-835 12345835» 45,300.75",
        "bank_account=«12345836»  10,00,000",
        "Account, «12345837» 5,000 and 45,300.75",
        "account «12345838» -1,200.50, a refund",
    ],
    "month-by-its-name": [
        "account «12345839» 15 Sep 2026",
        "Acc. No. «1234567840» 5-Sep-26",
        "BSB «062-841»: «12345841» 15 Sep 2026",
        "account no. «123842» 30 September 2026",
    ],
    "date-or-time-in-digits": [
        "account «12345843» 15/09/2026",
        "A/c No. «001234567844» 15.09.26 paid",
        "acct «12345845» 15/09",
        "account: «12345846» 09/2026",
        "a/c «12345847» 2026/09/15",
        "account no «12345848» 10:30",
        "account «12345849» 15-09-26",
        "account «1234 5850» 09-2026",
        "account «0012 3456 7851» 2026/27",
    ],
    "after-a-dash": [
        "account «12345852»-1,200.50",
        "A/c No. «001234567853»-15.09.2026.pdf",
        "account «12345854» - 15/09/2026",
    ],
}
LEDGER_CODE_BEFORE_A_FIGURE: dict[str, list[str]] = {
    "amount-with-commas": [
        "coded to account 4010 12,000.50",
        "account 404 120,000",
        "a/c 40100 1,200.50 and 5,000",
        "acc: 40100 1,20,000",
        "account=41000 12,000.50",
        "account 4010 -12,000.50",
        "coded to account 4010 - 12,000.50",
        "account 4010 12,000.50 «876 549 841»",
    ],
    "date-or-time": [
        "account 4010 15/09/2026",
        "account no. 40100 15 Sep 2026",
        "account: 610 2026/09/15",
        "Acct 40100 10:30",
        "account 4010 15-09-26",
        "account 4010 - 15.09.2026",
        "account 40 10 15/09/2026",  # the exception for groups is for amounts only
    ],
    # one digit, a dash and four digits: MYOB
    "code-with-a-dash": ["coded to account 4-1010 12,000.50", "account 6-1200 15/09/2026"],
    # rule 1 asks for eight digits there
    "after-other-signs": ["paid on account, 120000 15/09/2026", "paid on account, 1200000 5,000.50"],
}
# Masked today, and to stay so: the comma may be one of a list, and what looks like a figure a part of the number.
NUMBER_BEFORE_A_COMMA: dict[str, list[str]] = {
    "account-number": [
        "account «12345855»,200.50",
        "account «1234 5856»,200.50",
        "account «12 345 857»,200.50",
        "Account, «12 345 858»,200.50",
        "BSB «062-859», «1 234 859»,200.50",
        "BSB: «062-860»; «12 345 860»,200.50",
        "account «123 456 861»,200.50",  # 861,200.50 stays, and with it no other digit
        "account «123-457-862»,200.50",
        "account «1234-863»,200.50",
        "account «1234 064»,200.50",  # no amount begins with 0
    ],
    # no ledger code is written there, so one group with too few digits is none (ISS-0089)
    "behind-a-bsb": [
        "BSB «062-889», «1234 897»,200.50",
        "BSB: «062-890»; «123 898»,250.50",
        "BSB/Account: «062-891»: «5900 89»,500",
        "BSB «062-892»\t«12 899»,200.50",
    ],
    # "000,123" and "865,123" are no amounts
    "bsb-with-a-space": ["BSB «062 000»,«123 864»", "BSB «062 865»,«123 865»"],
    "tfn": [
        "TFN «876 549 868»,500",
        "TFN «876 549 876»,500.50",
        "account «876 549 884»,500.00",
        "ref 4010 «876 549 892»,500",
    ],
}

# -- the cases of rule 6 ---------------------------------------------------------------------------

# Each of these is shown today, whole or in large part: what stands before the number was chosen for it.
BEHIND_OTHER_DIGITS: dict[str, list[str]] = {
    # the last two digits before a TFN and its nine pass for an ABN
    "tfn-behind-a-date": [
        "2026-09-14 «876 543 052»",
        "paid 2026/09/25 «876 543 079» in full",
        "15/09/28 «876 543 584»",
        "15-09-24 «876 543 647»",
        "15.09.26 «876 543 769»",
        "5/9/27 «876 547 603»",
        "15-Sep-26 «876 544 321»",
        "15 Sep 28 «876 544 443»",
        "15/10 «876 543 115»",
        "2026-09-16 «876543174»",
        "2026-09-07-«876-543-576».pdf",
        "2026-09-13\u00a0«876\u00a0543\u00a0620»",
        "a/c 2026-09-03 «876 543 639»",
    ],
    "tfn-behind-a-month-or-a-financial-year": [
        "2026-09 «876 543 698»",
        "2023-24 «876 544 506»",
        "2029\u201330 «876 544 565»",
        "2025/26 «876 544 628»",
        "FY 22-23 «876 544 782»",
        "Sep-24 «876 545 073»",
        "September 26 «876 545 195»",
        "AY 2026-27 «876 548 477»",
    ],
    "tfn-behind-a-time-or-an-amount": [
        "10:40 «876 543 028»",
        "2026-09-15 10:30:35 «876 543 060»",
        "1,200.46 «876 543 087»",
        "120000.31 «876543123»",
    ],
    # the year and the first eight digits of the number pass for an Aadhaar number
    "aadhaar-behind-a-date": [
        "31-03-2027 «2345 6789 1008»",
        "31/03/2027 «2345 6789 1012»",
        "31.03.2027 «2345 6789 1020»",
        "5/3/2027 «2345 6789 1839»",
        "31 Mar 2027 «2345 6789 1031»",
        "March 2027 «2345 6789 1049»",
        "03/2027 «2345 6789 1054»",
        "2026-2027 «2345 6789 1065»",
    ],
    # nothing tells which twelve digits are meant
    "aadhaar-behind-four-or-eight-digits": [
        "«2027 2345 6789 1077»",
        "born 15 09 «2015 2345 6789 1083»",
        "ref «2101 2345 6789 1096» of the client",
        "«2309-2345-6789-1106».pdf",
        "«20260105 2345 6789 1110»",
        "«2416 2210 2345 6789 1123»",
    ],
    # nor which nine
    "tfn-behind-three-or-six-digits": [
        "«102 876 543 036»",
        "«101 224 876 543 044»",
        "ref «101224 876 543 095» of the client",
        "«401-876-543-107».pdf",
        "«115 876 545 440» «876 545 459»",  # and then six digits of the second one stay as well
    ],
    # eleven digits with the check digits of an ABN, but not in the groups of one
    "tfn-behind-two-five-or-eight-digits": [
        "52 «876543131»",
        "20260112 «876 543 158»",
        "ref 12002393 «876 543 166»",
        "ref 12220 «876 543 182»",
    ],
    # today the bank number ends after some 24 characters, in the middle of the next one
    "behind-a-long-bank-number": [
        "account no. «501001234567890601» «2345 6789 1134»",
        "A/c No. «0012 3456 7890 602» «2345 6789 1147»",
        "account no. «50100123456789012603» «876 543 411»",
        "A/c No: «0012 3456 7890 1604» «876 543 604»",
        "A/c No. «1234 5678 9012 3456 83» «876 545 160»",  # its last two digits and the TFN pass for an ABN
    ],
}

# Masked today, and to stay so. The numbers are ordinary ones, but for the pairs that say otherwise.
BESIDE_OTHER_DIGITS: dict[str, list[str]] = {
    "digits-behind-it": [
        "«876 543 612» 2026-09-15",
        "«876 543 655» 15 09 2026",
        "«876 543 671» 15/09/26",
        "«2345 6789 1152» 2026-09-15",
        "«2345 6789 1168» 15.09.2026",
        "«2345 6789 1175» 2026",
        "«876543718» 2026-27",
        "«876-543-726»-2026-09-15.pdf",
        "«876 543 750» 1200.50",
    ],
    "a-date-before-it": [
        "15-09-2026 «876 543 777»",
        "15 09 2026 «876 543 785»",
        "15 Sep 2026 «876 543 793»",
        "2026 «876543813»",
        "2026-09-15 «2345 6789 1181»",
        "15/09/26 «234567891199»",
        "2026-09-15  «876 543 821»",
        "2026-09-15 10:30:15, «876 543 848»",
    ],
    "another-number": [
        "«876 543 856» «876 543 864»",
        "«876 543 872» «876 543 880» «876 543 899»",
        "«2345 6789 1201» «2345 6789 1217»",
        "«2345 6789 1229» «2345 6789 1238» «2345 6789 1240»",
        "«2345 6789 1255» «876 543 900»",
        "«876 543 919» «2345 6789 1264»",
        "«876543927» «876543935»",
        "«234567891272» «876543943» «234567891286»",
        "«876-543-951»-«2345-6789-1293».pdf",
        "«876 544 269» «876 545 006»",  # the last group of one and the first two of the other pass for a TFN
        "«2345 6789 1650» «2345 6789 1666»",  # and two groups of one with one of the other for an Aadhaar number
    ],
    "digits-that-belong-to-no-number": [
        "404 «876 543 978»",
        "3 «876 543 986»",
        "12 «876 544 009»",
        "404 100 «876 544 025» 500",
        "1234 «2345 6789 1303»",
        "1,«876 544 033»,ZZZ Pty Ltd",
        "17 900 000 076 «876 544 041»",
        "TFN/ABN «876 544 068»/17 900 000 076",
        "«2026-2027-4504»",  # an Aadhaar number, though it begins as a financial year does
    ],
    "a-bank-number": [
        "account=«50100123456789012605» «234567891319»",
        "account no. «001234567606» «876 544 076»",
        "account no. «001234567607» «2345 6789 1326»",
        "account no. «50100123456789012608» «ZZZPB3016Q»",
        "A/c No. «0012 3456 7890 1609» «ZZZPC3017Q»",
    ],
}

# What is no part of a number beside it, and is masked with the figures behind it today: the year and they pass
# for an Aadhaar number, or a reference and an amount do.
DATES_BESIDE_FIGURES: dict[str, list[str]] = {
    "date": ["31-03-2027 1200 8750", "01/04/2026 1200 5250", "30 Sep 2026 1200 5250 500"],
    "month-or-financial-year": ["September 2026 1200 5250", "2026-2027 1150"],
    "amount": ["NEFT 20450004 4500.50"],
}
# A number whose last group looks like a year, so that a month or a financial year seems to follow; readable today (ISS-0089).
YEAR_AT_THE_END: dict[str, list[str]] = {
    "before-an-amount": [
        "«2345 6789 2001»-12,000.50",
        "UID: «2345 6789 2017»-12,000",
        "ref «2345-6789-2029»-10,50,000.00 CR",
        "«2345 6789 2038»-39,500.25",
        "«2345 6789 2040»/41,000.50",
        "account «1887 2029»-12,000.50 CR",
        "A/c No. «887 2049»-12,000",
        "BSB «062-887», «1888 2034»-12,000.50",
        "account «1889 2035»-12.50",
    ],
    "before-a-date-or-a-time": [
        "account «1890 2029»-12 Sep 2026",
        "a/c «1891 2030»-12/09/2026",
        "acct: «1892 2031»-12.09.2026.pdf",
        "account no. «1893 2033»-10:30",
    ],
    "directly-after-its-name": [
        "UID: «2345 6789 2055»-12",
        "Aadhaar no. «2345 6789 2064»-09-15.pdf",
        "aadhaar card «2345 6789 1991»-92",
        "uid-«2345-6789-2072»-10-05.pdf",
    ],
}
# Readable today, and to stay so.
MONTHS_BESIDE_A_COMMA: dict[str, list[str]] = {
    "list-of-months": [
        "account 2026-10,2026-11",
        "account_2026-11, 2026-12.pdf",
        "GSTR-3B 2026-10,2026-11,2026-12",
    ],
    "code-and-month": [
        "account 4010 2026-12",
        "account 4010 2026-09,250.50",  # no amount begins with 0
        "account 4010 2026-12, 12,000.50",
        "account 4010 2026-27, 5,000",
    ],
    "whole-date": ["account 4010 2026-09-12,500.50", "account,2026-10-11,500.50"],
    "wrong-check-digits": ["UID: 2345 6789 2034-12", "Aadhaar no. 2345 6789 2065-09-15.pdf"],
}
# The same where the year or the digits are joined to the name of an identifier; readable today (ISS-0089, asked for by
# the user).
FIGURES_JOINED_TO_A_NAME = ["UID2026-2027 4504", "TFN404 500 878.50"]

# -- the cases of rule 7 ---------------------------------------------------------------------------

# Each has the check digit of an ACN, and would pass for a TFN as well.
ACN_AFTER_ITS_NAME: list[str] = [
    "ZZZ Pty Ltd ACN 876 543 001",
    "ACN: 876 543 190",
    "A.C.N. 876 543 592",
    "ACN 876543663",
    "ACN no. 876 543 734",
    "ACN No: 876 543 805",
    "(acn 876 543 994)",
    "ACN\u00a0876\u00a0544\u00a0348",
    "ACN 876 544 017 2026-09-15",
    "2026-09-15 ACN 876 544 277",
    "ACN 876 544 400 «876 544 084»",
]
NO_ACN: dict[str, list[str]] = {
    "wrong-check-digit": ["ACN «876 544 092»", "ACN: «876544104»", "ACN 900 000 035 «876 544 112»"],
    # with the check digit of an ACN
    "not-directly-after-the-name": [
        "ZZZ Pty Ltd «876 544 419»",
        "TFN «876 544 660»",
        "the ACN or the TFN: «876 544 679»",
        "ACN 900 000 026, «876 544 731»",
        "ACN 2026-09-15 «876 544 802»",
    ],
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
    # the last nine digits of each ABN pass for a TFN
    "abn-beside-other-digits": [
        "2026-09-15 79 900 000 009",
        "15/09/26 74 900 000 041 1,200.50",
        "FY 2026-27 85 900 000 068",
        "59 900 000 092 2026-09-15",
        "10:30 11 900 000 017 paid",
        "38900000084 15-09-2026",
        "ref 404 100 17 900 000 076",
        "lot 11 900 000 017 of 3",
        "ABN 53 900000033, ABN: 32 900000025",
        # and its last two groups with the three digits behind them
        "ABN 85 900 000 068 101 George Street",
    ],
    "statement-lines": [
        "2026-09-15 1,20,000.50 500.00",
        "15/09/2026 NEFT 000123 1,200.50 45,300.75",
        "15-Sep-26 CHQ 000104 5,000.00 1,45,300.75",
        "2026-09-15 INV-2026-000124 120000.50",
        "bill 2026091 15.09.2026 45000",
        "GSTR-3B 2026-27 404 500",
        "404 500 120 996",
        "2024 2025 2026 2027",
        "01-04-2026 31-03-2027 12 345",
        "10:30 2026-09-15 876 543",
    ],
    "asterisks-and-brackets": [
        "fee per account * 120000 units",
        "* 1234567890 units, 5 * 50100123456 units",
        "[12345678] of the accounts",
        "BSB of the branch (120000 clients)",
    ],
}

GROUPS = (
    *(BANK_WORDS, SPACES_AND_DASHES, JOINED, WRONGLY_MASKED_TODAY, READABLE),
    *(BEHIND_OTHER_DIGITS, BESIDE_OTHER_DIGITS, DATES_BESIDE_FIGURES, NO_ACN),
    *(YEAR_AT_THE_END, MONTHS_BESIDE_A_COMMA),
    *(UNDERSCORES, NO_IDENTIFIER_WITH_UNDERSCORES, BEHIND_A_BSB, NO_ACCOUNT_BEHIND_A_BSB),
    *(IN_GROUPS_BEHIND_A_BSB_BEFORE_A_FIGURE, FIGURE_BEHIND_A_NUMBER, LEDGER_CODE_BEFORE_A_FIGURE),
    NUMBER_BEFORE_A_COMMA,
)
ALL = [case for group in GROUPS for cases in group.values() for case in cases]
ALL += ACN_AFTER_ITS_NAME + FIGURES_JOINED_TO_A_NAME

# -- reading what is shown -------------------------------------------------------------------------

_MARKED = re.compile("«(.+?)»")
# One number, or several with nothing but a space or a dash between them. (What becomes of that sign is up to the
# fix: a mask may go on over it.)
_SIDE_BY_SIDE = re.compile("«[^«»]+»(?:(?:[ +-]|%20)«[^«»]+»)*")


def unmarked(case: str) -> str:
    return re.sub("[«»]", "", case)


def _plain(number: str) -> str:
    """Letters and digits of a number, with percent-encoding and the escapes of quoted data undone."""
    escapes = re.sub(r"\\(?:x[0-9a-f]{2}|u[0-9a-f]{4})", " ", unquote(unquote(number)))
    return re.sub(r"[^0-9A-Za-z]", "", escapes)


def wrong(case: str, shown: str) -> bool:
    """Whether ``shown`` has more than the last four characters of a marked number, nothing in its place, or
    other text around it."""
    around = "(.+?)".join(re.escape(part) for part in _SIDE_BY_SIDE.split(case))
    m = re.fullmatch(around, shown, re.DOTALL)
    if m is None:
        return True
    for numbers, mask in zip(_SIDE_BY_SIDE.findall(case), m.groups(), strict=True):
        ends = [[number[-n:] for n in (4, 3, 2, 1)] for number in map(_plain, _MARKED.findall(numbers))]
        if not re.fullmatch("".join(f"(?:{'|'.join(end)})?" for end in ends), _plain(mask)):
            return True
    return False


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


@pytest.mark.parametrize("behind", BEHIND_OTHER_DIGITS)
def test_number_directly_behind_other_digits_is_masked(shown: Shown, behind: str) -> None:
    """Source: CLAUDE.md "Data protection" and ISS-0077, "actual". Rule 6: what stands before a number does not
    decide whether it is masked. Where two numbers could share digits, both are hidden; a date, a time and an
    amount beside a number stay as they are."""
    assert faults(BEHIND_OTHER_DIGITS[behind], *shown) == {}


@pytest.mark.parametrize("beside", BESIDE_OTHER_DIGITS)
def test_number_beside_other_digits_stays_masked(shown: Shown, beside: str) -> None:
    """Source: CLAUDE.md "Data protection" and ISS-0077, "expected". Rule 6 where it holds today: digits behind a
    number, numbers side by side, and digits beside it that belong to none, which stay readable."""
    assert faults(BESIDE_OTHER_DIGITS[beside], *shown) == {}


@pytest.mark.parametrize("kind", DATES_BESIDE_FIGURES)
def test_date_or_amount_beside_figures_is_readable(shown: Shown, kind: str) -> None:
    """Source: app/masking.py ("keep ordinary amounts readable") and CLAUDE.md "Audit trail". Rule 6: the digits of
    a date, a financial year or an amount are no part of a number, so they do not make one up with a figure."""
    assert faults(DATES_BESIDE_FIGURES[kind], *shown) == {}


@pytest.mark.parametrize("figure", YEAR_AT_THE_END)
def test_number_that_ends_like_a_year_is_masked_before_a_figure(shown: Shown, figure: str) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-26 (ISS-0089: an amount with commas or a date
    is no part of the number before it). Rule 6: the 12 of "2029-12,000.50" belongs to the amount, so 2029-12 is no month."""
    assert faults(YEAR_AT_THE_END[figure], *shown) == {}


@pytest.mark.parametrize("kind", MONTHS_BESIDE_A_COMMA)
def test_month_or_date_before_a_comma_is_readable(shown: Shown, kind: str) -> None:
    """Source: app/masking.py ("keep ordinary amounts readable") and CLAUDE.md "Audit trail". Rules 5 and 6: months and whole
    dates stay what they are, in a list and before the next field of a CSV file."""
    assert faults(MONTHS_BESIDE_A_COMMA[kind], *shown) == {}


def test_acn_after_its_name_stays_readable(shown: Shown) -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0078); the check digit: ASIC, Datastream Messages Specification
    2.80, Appendix B, https://download.asic.gov.au/media/ftefncyp/messspec.pdf. Rule 7."""
    assert faults(ACN_AFTER_ITS_NAME, *shown) == {}


@pytest.mark.parametrize("why", NO_ACN)
def test_nine_digits_that_are_no_acn_stay_masked(shown: Shown, why: str) -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0078): "Without the word, or with a wrong check digit, nothing
    changes". Rule 7: a TFN is not readable because an ACN is named near it."""
    assert faults(NO_ACN[why], *shown) == {}


@pytest.mark.parametrize("form", UNDERSCORES)
def test_number_grouped_with_underscores_is_masked(shown: Shown, form: str) -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0085) and CLAUDE.md "Data protection". Rule 3: "_" is what stands
    between the groups in the name of a file; directly after the word that names the number it is masked."""
    assert faults(UNDERSCORES[form], *shown) == {}


@pytest.mark.parametrize("why", NO_IDENTIFIER_WITH_UNDERSCORES)
def test_other_digits_grouped_with_underscores_stay_readable(shown: Shown, why: str) -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0085: "ZZZ_876_543_202.pdf stays readable"). Rule 3: without the
    word directly before them, or with wrong check digits, nothing changes, dates and times least of all."""
    assert faults(NO_IDENTIFIER_WITH_UNDERSCORES[why], *shown) == {}


@pytest.mark.parametrize("sign", BEHIND_A_BSB)
def test_account_number_behind_a_bsb_is_masked(shown: Shown, sign: str) -> None:
    """Source: the user's decision of 2026-12-25 (ISS-0084) and CLAUDE.md "Data protection". Rule 1: a BSB and an account
    number are written as a pair, and the word stands only before the first."""
    assert faults(BEHIND_A_BSB[sign], *shown) == {}


@pytest.mark.parametrize("what", NO_ACCOUNT_BEHIND_A_BSB)
def test_what_else_stands_behind_a_bsb_stays_readable(shown: Shown, what: str) -> None:
    """Source: the user's decisions of 2026-12-25 (ISS-0084, and the two rulings it leaves as they are) and
    app/masking.py ("keep ordinary amounts readable"). Rule 1: the BSB is masked, as today, and nothing else."""
    assert faults(NO_ACCOUNT_BEHIND_A_BSB[what], *shown) == {}


@pytest.mark.parametrize("figure", IN_GROUPS_BEHIND_A_BSB_BEFORE_A_FIGURE)
def test_account_number_in_groups_behind_a_bsb_is_masked_before_a_figure(shown: Shown, figure: str) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decisions of 2026-12-25 (ISS-0084: "Another figure behind the
    account number does not keep it readable") and 2026-12-26 (ISS-0089). Rule 1: the digits of the figure do not count
    as the number's, so it has no more than ten."""
    assert faults(IN_GROUPS_BEHIND_A_BSB_BEFORE_A_FIGURE[figure], *shown) == {}


@pytest.mark.parametrize("figure", FIGURE_BEHIND_A_NUMBER)
def test_figure_behind_an_account_number_stays_whole(shown: Shown, figure: str) -> None:
    """Source: the user's decision of 2026-12-26 (ISS-0089) and CLAUDE.md "Audit trail": what is masked is stored so, and
    1,200.50 must not be read as 781,200.50. Rule 1: the number is masked, and the figure is no part of it."""
    assert faults(FIGURE_BEHIND_A_NUMBER[figure], *shown) == {}


@pytest.mark.parametrize("figure", LEDGER_CODE_BEFORE_A_FIGURE)
def test_ledger_code_before_a_figure_stays_readable(shown: Shown, figure: str) -> None:
    """Source: the user's decision of 2026-12-26 (ISS-0089); a code with a dash: MYOB, module docstring ("Wording"). Rule 1:
    what stands before a figure is judged by itself, and rule 5: fewer digits than the table asks for stay readable."""
    assert faults(LEDGER_CODE_BEFORE_A_FIGURE[figure], *shown) == {}


@pytest.mark.parametrize("what", NUMBER_BEFORE_A_COMMA)
def test_number_whose_last_digits_look_like_an_amount_stays_masked(shown: Shown, what: str) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-26 (ISS-0089, "with its exception"). Rule 1: in
    a line of a CSV file the comma ends the number, so its last group and the next field look like an amount."""
    assert faults(NUMBER_BEFORE_A_COMMA[what], *shown) == {}


def test_date_or_amount_joined_to_the_name_of_an_identifier_is_readable(shown: Shown) -> None:
    """Source: the user's decision of 2026-12-26 (ISS-0087: canaries for what only unit tests held). Rule 6 also where rule
    4 looks for a number: the digits of a financial year and of an amount are no part of one."""
    assert faults(FIGURES_JOINED_TO_A_NAME, *shown) == {}


def test_text_that_is_masked_is_not_changed_again(harness: Harness, shown: Shown) -> None:
    """Source: CLAUDE.md "Audit trail": a summary is masked when it is stored and again when it is audited, and the two must
    say the same. Rule 6: what stands beside a mask is judged as it was beside the number."""
    seed(harness)
    texts = list(dict.fromkeys(shown[0].values()))
    task, audited = run_quoting(harness, Quoting(texts))
    for again in (task["result"]["missing"], audited["missing"]):
        assert {text_: t for text_, t in zip(texts, again, strict=True) if t != text_} == {}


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


def test_number_beside_a_date_is_masked_in_a_summary_and_an_error(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and "Canary tests"; ISS-0077. Rules 6 and 7 in the ``summary`` and the
    ``error`` of a task, and in their audit entries."""
    seed(harness)
    summary = (
        "2026-09-01 «876 544 120» of ACN 876 544 991, born 15 09 «2027 2345 6789 1335», 31 Mar 2027 1200 8750"
    )
    task, audited = run_quoting(harness, Quoting([unmarked(summary)]))
    places = (task["summary"], task["result"]["summary"], audited["summary"])
    assert [place for place in places if wrong("could not read " + summary, place)] == []
    error = "FY 29-30 «876 545 424», «132 876 544 139», A/c No. «0012 3456 7890 1631» «876 544 147»"
    task, audited = run_quoting(harness, Quoting([unmarked(error)], fail=True))
    places = tuple(place[place.index("could not read") :] for place in (task["error"], audited["error"]))
    assert [place for place in places if wrong("could not read " + error, place)] == []


def test_number_beside_a_date_is_masked_in_a_reason(harness: Harness) -> None:
    """Source: README "Withdrawing a document" and ISS-0077. Rules 1, 6 and 7 in the answer, the list of documents
    and the audit log."""
    firm = seed_firm(harness, IN_DATASET, PEOPLE_IN)
    document_id = upload_as(harness, firm.partner, firm.client_id, "note.txt", b"a synthetic note")
    reason = (
        "15/09/28 «876 545 609» and ref «2805 2345 6789 1342» are of another client, **A/c No.:** «001234567632» too;"
        " ACN 876 545 014 and 2026-09-15 17 900 000 076 are right"
    )
    answer = withdraw_ok(harness, firm.partner, firm.client_id, document_id, unmarked(reason))
    listed = harness.api.get(f"/api/clients/{firm.client_id}/documents", headers=firm.partner.auth).json()
    _, action, _, data = audit_rows(harness)[-1]
    assert action == "document.withdrawn"
    places = (answer["withdrawn"], listed[0]["withdrawn"], json.loads(data))
    assert [p["reason"] for p in places if wrong(reason, p["reason"])] == []


def test_number_beside_a_date_is_masked_in_a_file_name(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and ISS-0077. Rules 6 and 7 in the name that the upload and the list of
    documents show; no number is in Intake's tasks or in the audit log either."""
    seed(harness)
    names = [
        "2026-09-18 «876 544 155».pdf",
        "Form 26AS 2022-23 «876 545 641».pdf",
        "31.03.2027 «2345 6789 1357».pdf",
        "«20260901-2345-6789-1361».csv",
        "bank%20statement%202026-09-14%20«876%20544%20218».pdf",
        "ACN 876 545 274 2026-27.pdf",
    ]
    uploads = [
        upload_ok(harness, FIRM, CLIENT, unmarked(n), f"file {i}".encode()) for i, n in enumerate(names)
    ]
    listed = harness.api.get(f"/api/clients/{CLIENT}/documents", headers=harness.headers(FIRM)).json()
    by_id = {d["document_id"]: d["filename"] for d in listed}
    shown = {n: [up["filename"], by_id[up["document_id"]]] for n, up in zip(names, uploads, strict=True)}
    assert {n: places for n, places in shown.items() if any(wrong(n, p) for p in places)} == {}
    numbers = tuple(number for name in names for number in _MARKED.findall(name))
    tasks = json.dumps([harness.task(FIRM, up["task_id"]) for up in uploads])
    assert leaks(tasks, numbers) == []
    assert leaks("\n".join(" ".join(row) for row in audit_rows(harness)), numbers) == []


def _wrong_in_a_reason(h: Harness, reason: str) -> list[str]:
    """What is shown wrongly of ``reason``, given for a withdrawal: in the answer, the list of documents and the
    audit log."""
    firm = seed_firm(h, IN_DATASET, PEOPLE_IN)
    document_id = upload_as(h, firm.partner, firm.client_id, "note.txt", b"a synthetic note")
    answer = withdraw_ok(h, firm.partner, firm.client_id, document_id, unmarked(reason))
    listed = h.api.get(f"/api/clients/{firm.client_id}/documents", headers=firm.partner.auth).json()
    _, action, _, data = audit_rows(h)[-1]
    assert action == "document.withdrawn"
    places = (answer["withdrawn"], listed[0]["withdrawn"], json.loads(data))
    return [p["reason"] for p in places if wrong(reason, p["reason"])]


def _wrong_in_file_names(h: Harness, names: list[str]) -> dict[str, list[str]]:
    """The names that the upload or the list of documents shows wrongly. No number is in Intake's tasks or in the
    audit log either."""
    seed(h)
    uploads = [upload_ok(h, FIRM, CLIENT, unmarked(n), f"file {i}".encode()) for i, n in enumerate(names)]
    listed = h.api.get(f"/api/clients/{CLIENT}/documents", headers=h.headers(FIRM)).json()
    by_id = {d["document_id"]: d["filename"] for d in listed}
    shown = {n: [up["filename"], by_id[up["document_id"]]] for n, up in zip(names, uploads, strict=True)}
    found = {n: places for n, places in shown.items() if any(wrong(n, p) for p in places)}
    if not found:
        numbers = tuple(number for name in names for number in _MARKED.findall(name))
        tasks = json.dumps([h.task(FIRM, up["task_id"]) for up in uploads])
        assert leaks(tasks, numbers) == []
        assert leaks("\n".join(" ".join(row) for row in audit_rows(h)), numbers) == []
    return found


def test_number_grouped_with_underscores_is_masked_in_a_reason(harness: Harness) -> None:
    """Source: README "Withdrawing a document" and the user's decision of 2026-12-25 (ISS-0085). Rule 3 in the answer, the
    list of documents and the audit log."""
    reason = (
        "Wrong client: tfn_«876_549_214».pdf and Aadhaar «2345_6789_2142»; ZZZ_876_549_222.pdf of 2026_0915_0927"
        " is the right one"
    )
    assert _wrong_in_a_reason(harness, reason) == []


def test_number_grouped_with_underscores_is_masked_in_a_file_name(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-25 (ISS-0085). Rule 3 in the name that the
    upload and the list of documents show."""
    names = [
        "TFN_«876_549_230».pdf",
        "aadhaar_«2345_6789_2157»_front.jpg",
        "director%20tfn%20«876_549_249».pdf",
        "UID«2345_6789_2161»_2026_0915.pdf",
        "ZZZ_876_549_257.pdf",
        "scan_2026_0915_0936.pdf",
    ]
    assert _wrong_in_file_names(harness, names) == {}


def test_longer_name_or_bracket_before_a_number_with_underscores_in_a_reason(harness: Harness) -> None:
    """Source: README "Withdrawing a document" and the user's decision of 2026-12-25 (ISS-0087). Rules 3 and 4 in the
    answer, the list of documents and the audit log."""
    reason = (
        "TFN («876_549_659») and Aadhaar card «2345_6789_2368» are another client's; tax_file_number_«876_549_667».pdf"
        " too; ZZZ_876_549_675.pdf is the right one"
    )
    assert _wrong_in_a_reason(harness, reason) == []


def test_longer_name_or_bracket_before_a_number_with_underscores_in_a_file_name(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-25 (ISS-0087). Rules 3 and 4 in the name that
    the upload and the list of documents show."""
    names = [
        "tax_file_number_«876_549_683».pdf",
        "Aadhaar_card_«2345_6789_2375».pdf",
        "TFN («876_549_691»).pdf",
        "TFN, «876_549_703».pdf",
        "Aadhaar%20card%20%28«2345_6789_2381»%29.jpg",
        "TaxFileNumber«876549711».pdf",
        "tax_file_876_549_738.pdf",
        "Aadhaar_card_2026_0915_1203.jpg",
    ]
    assert _wrong_in_file_names(harness, names) == {}


def test_account_number_behind_a_bsb_is_masked_in_a_reason(harness: Harness) -> None:
    """Source: README "Withdrawing a document" and the user's decision of 2026-12-25 (ISS-0084). Rule 1 in the answer, the
    list of documents and the audit log."""
    reason = (
        "Shows BSB «062-755», «12345755» of another client and\nBSB/Account: «062-756»/«123757»;"
        " BSB «062-758», 2026-09-15 is right"
    )
    assert _wrong_in_a_reason(harness, reason) == []


def test_account_number_behind_a_bsb_is_masked_in_a_file_name(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-25 (ISS-0084). Rule 1 in the name that the
    upload and the list of documents show."""
    names = [
        "BSB «062-759», «12345759».pdf",
        "BSB-Acc «062-760»; «123761» statement.pdf",
        "BSB%20«062-762»%2C%20«12345762».pdf",
        "BSB «062-763», 2026-09.pdf",
    ]
    assert _wrong_in_file_names(harness, names) == {}


def test_account_number_before_a_colon_or_a_balance_is_masked_in_a_reason(harness: Harness) -> None:
    """Source: README "Withdrawing a document" and the user's decision of 2026-12-25 (ISS-0087). Rule 1 in the answer, the
    list of documents and the audit log."""
    reason = (
        "Another client's BSB «062-804»: «12345804», paid to BSB «062-805», «12345805» 1200;"
        " BSB «062-806»: 2026-09-15 is right"
    )
    assert _wrong_in_a_reason(harness, reason) == []


def test_account_number_before_a_colon_or_a_balance_is_masked_in_a_file_name(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-25 (ISS-0087). Rule 1 in the name that the
    upload and the list of documents show."""
    names = [
        "BSB «062-807», «12345807» 1200.pdf",
        "BSB%20«062-808»%3A%20«12345808».pdf",
        "BSB «062-809», 12345678901 1200.pdf",
    ]
    assert _wrong_in_file_names(harness, names) == {}


def test_figure_behind_an_account_number_in_a_reason(harness: Harness) -> None:
    """Source: README "Withdrawing a document" and the user's decision of 2026-12-26 (ISS-0089). Rule 1 in the answer, the
    list of documents and the audit log."""
    reason = (
        "Another client's: BSB «062-870», «1234 5870» 250,000 CR, and account «12345871» 15 Sep 2026;"
        " it belongs to account 4010 12,000.50"
    )
    assert _wrong_in_a_reason(harness, reason) == []


def test_figure_behind_an_account_number_in_the_note_of_a_figure(harness: Harness) -> None:
    """Golden: in-gstr3b-2026-09, no document uploaded. Source: tests/m3_support.py item 6 (a figure entered by
    hand has the preparer's note as its lineage) and the user's decision of 2026-12-26 (ISS-0089). Rule 1 in what the approver
    reads beside the figure."""
    firm, return_id = india_draft(harness, [])
    note = "Paid from account «12345872» 1,200.50 on 5 Sep 2026, coded to account 4010 1,200.50 and 40100 5/9/2026"
    field = "4(A)(5).central_tax"
    by_hand = [{"field": field, "amount": "1200.50", "note": unmarked(note)}]
    version = get_return(harness, firm.preparer, return_id)["version"]
    ok(edit(harness, firm.preparer, return_id, version, by_hand), 200, "enter by hand")
    (entry,) = figures(get_return(harness, firm.manager, return_id))[field]["lineage"]
    assert not wrong(note, entry["note"]), entry["note"]


def test_figure_behind_an_account_number_in_a_file_name(harness: Harness) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-26 (ISS-0089). Rule 1 in the name that the
    upload and the list of documents show."""
    names = [
        "BSB «062-873», «123 456 873» 15 Sep 2026.pdf",
        "account «12345874» 1,200.50.pdf",
        "A-c No. «001234567875» 15.09.2026.pdf",
        "BSB%20«062-876»%2C%20«1234%205876»%20250,000.pdf",
        "UID «2345 6789 2086»-09-15.pdf",
        "account «1894 2037»-12,000.50.pdf",
        "account 4010 15 Sep 2026.csv",
        "account 4-1010 12,000.50.csv",
    ]
    assert _wrong_in_file_names(harness, names) == {}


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
    # rule 6, in a fact named for a bank account and in others
    "beside-other-digits": {
        "recovery_account": ["«501001234567890641» «2345 6789 9993»", "«0012 3456 7890 1642» «876 548 990»"],
        "director_details": "2026-09-09 «876 544 250»",
        "karta_details": ["«2027 2345 6789 1374»"],
    },
    # an ABN is no exception in a fact named for a bank account
    "abn-as-a-bank-number": {"settlement_account": "«59 900 000 092»", "trust_account": 53900000033},
    # the name is the word before the value: "_" between the groups (ISS-0085), and the number behind a BSB (ISS-0084)
    "underscores": {
        "tfn_us": "«876_549_265»",
        "trustee_tfn": ["«876_549_273»", "«876_549-281»"],
        "spouse_aadhaar": "«2345_6789_2174»",
        "partner_uid": "«2345_6789_2188»",
    },
    "behind-a-bsb": {
        "refund_bsb": "«062-764»/«123764»",
        "bsb_account": "«062-765», «12765»",
        "bank_details": "BSB «062-766»; «12345766»",
    },
    # ISS-0087
    "colon-balance-and-longer-names": {
        "payee_bsb": "«062-810»: «123810»",
        "payment_details": ["BSB «062-811»: «12345811»", "BSB «062-812», «12345812» 1200"],
        "identity_details": "Aadhaar card «2345_6789_2399»",
        "tax_details": ["tax file number «876_549_746»", "TFN («876_549_754»)"],
        "trustee_tax_file_no": "(«876_549_762»)",
        "spouse_aadhaar_card": "[«2345_6789_2404»]",
    },
    # ISS-0089; without a mark: nothing in it is masked
    "a-figure-behind-it": {
        "rent_bsb": "«062-877», «1234 5877» 250,000",
        "wages_account": ["«12345878» 1,200.50", "«001234567879» 15 Sep 2026"],
        "payout_details": "BSB «062-880»: «123 456 880» 15 Sep 2026",
        "drawings_account": "4010 12,000.50",
        "suspense_account": "ledger 40101 120,000.50 of 15/09/2026",
        "clearing_account": "«12 345 881»,200.50",
        "nominee_aadhaar": "«2345 6789 2093»-12",
        "escrow_account": "«1895 2039»-12,000.50",
    },
    # ISS-0092: read as the comma of a list, but not where the digits behind the amount are a number by themselves
    "a-list-behind-a-comma": {
        "payroll_account": ["«063 123»,«456 789 012»", "«063 124»,«457 789 13»", "«063 125»,«458 789 0144»"],
        "contract_account": "4010 12,000 «1234 5882»",
    },
    "a-figure-behind-a-pair": {"super_account": "BSB «062-882»: «5167 882» 200,000"},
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
    "scan_of_return": "ZZZ_876_549_301.pdf",  # "_" and no word that names a TFN
    "scan_of_tax_file": "tax_file_876_549_770.pdf",
}

# An identifier in the name of a fact.
NUMBERS_IN_NAMES = {
    "«zzzpm3012q»": "holder",
    "tfn_«876543454»": "director",
    "aadhaar«234567890362»": "karta",
    "account_«001234567441»": "current",
}
NUMBERS_WITH_UNDERSCORES_IN_NAMES = {
    "tfn_«876_549_328»": "trustee",
    "aadhaar_no_«2345_6789_2190»": "spouse",
}
NUMBERS_AFTER_LONGER_NAMES_IN_NAMES = {
    "tax_file_number_«876_549_789»": "settlor",
    "aadhaar_card_«2345_6789_2415»": "guardian",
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
    **{
        unmarked(n): v
        for names in (
            NUMBERS_IN_NAMES,
            NUMBERS_WITH_UNDERSCORES_IN_NAMES,
            NUMBERS_AFTER_LONGER_NAMES_IN_NAMES,
        )
        for n, v in names.items()
    },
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


def test_identifier_with_underscores_in_the_name_of_a_fact_is_masked(recorded: Recorded) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-25 (ISS-0085). Rules 2 and 3."""
    names = {value: name for name, value in recorded.audited.items() if isinstance(value, str)}
    seen = {name: names.get(v, "<absent>") for name, v in NUMBERS_WITH_UNDERSCORES_IN_NAMES.items()}
    assert {name: shown for name, shown in seen.items() if wrong(name, shown)} == {}


def test_identifier_after_a_longer_name_in_the_name_of_a_fact_is_masked(recorded: Recorded) -> None:
    """Source: CLAUDE.md "Data protection" and the user's decision of 2026-12-25 (ISS-0087). Rules 2 and 3."""
    names = {value: name for name, value in recorded.audited.items() if isinstance(value, str)}
    seen = {name: names.get(v, "<absent>") for name, v in NUMBERS_AFTER_LONGER_NAMES_IN_NAMES.items()}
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


# Rules 6 and 7, with the numbers marked as in the cases above.
BESIDE_IN_ADDRESSES = {
    "behind-a-date": "/documents?q=2026-09-05%20«876%20544%20313»",
    "behind-a-year": "/documents?q=31-03-2027+«2345+6789+1388»",
    "behind-three-digits": "/«169-876-544-163».pdf",
    "behind-a-bank-number": "/documents?account_no=«50100123456789012651»+«876+544+171»&page=2",
    "acn": "/documents?q=ACN%20876%20545%20345",
}
BESIDE_IN_AN_ERROR = "15 Sep 24 «876 544 198», «2015 2345 6789 1390», ACN 876 545 416"
# "_" between the groups (rule 3, ISS-0085), and the account number behind a BSB (rule 1, ISS-0084).
UNDERSCORES_IN_ADDRESSES = {
    "underscores-tfn": "/tfn_«876_549_336».pdf",
    "underscores-aadhaar": "/documents?q=aadhaar%20«2345_6789_2208»&page=2",
    "underscores-encoded": "/documents?q=TFN%5F«876%5F549%5F344»",
    "underscores-no-word": "/documents?q=ZZZ_876_549_352.pdf",
}
BSB_IN_ADDRESSES = {
    "bsb-comma": "/documents?bsb=«062-767»,«12345767»&page=2",
    "bsb-encoded": "/documents?q=BSB%20«062-768»%20%2F%20«12345768»",
    "bsb-query": "/documents?q=BSB+«062-769»%2C+«123769»",
    "bsb-date": "/documents?q=BSB%20«062-770»,%202026-09-15",
}
# ISS-0087
MORE_SPELLINGS_IN_ADDRESSES = {
    "colon-behind-a-bsb": "/documents?q=BSB%20«062-813»%3A%20«12345813»&page=2",
    "balance-behind-the-account": "/documents?q=BSB+«062-814»%2C+«12345814»+1200",
    "brackets-before-a-tfn": "/documents?q=TFN%20%28«876_549_797»%29",
    "longer-name-of-a-tfn": "/tax_file_number_«876_549_809».pdf",
    "longer-name-encoded": "/documents?q=Aadhaar%5Fcard%20«2345%5F6789%5F2427»",
    "colon-and-a-time": "/documents?q=BSB%20«062-815»%3A%2010:30",
    "part-of-a-longer-name": "/tax_file_876_549_817.pdf",
}
# ISS-0089; the signs of the figure itself are encoded in one of them, where only the number counts
FIGURES_IN_ADDRESSES = {
    "figure-amount-behind-groups": "/documents?q=BSB%20«062-882»,%20«1234%205882»%20250,000&page=2",
    "figure-month-behind-groups": "/documents?q=BSB+«062-883»%3A+«123+456+883»+15+Sep+2026",
    "figure-all-encoded": "/documents?q=BSB%20«062-884»%2C%20«1234%205884»%20250%2C000",
    "figure-amount": "/documents?q=account%20«12345885»%201,200.50",
    "figure-date": "/documents?q=account+«12345886»+15/09/2026&page=2",
    "figure-code": "/documents?q=account%204010%2012,000.50",
    "figure-behind-a-year": "/documents?q=account%20«1896%202041»-12,000.50&page=2",
}
MARKED_ADDRESSES = (
    BESIDE_IN_ADDRESSES
    | UNDERSCORES_IN_ADDRESSES
    | BSB_IN_ADDRESSES
    | MORE_SPELLINGS_IN_ADDRESSES
    | FIGURES_IN_ADDRESSES
)
BESIDE = [
    *(Asked(case, f"/api/clients/{case}{unmarked(rest)}") for case, rest in MARKED_ADDRESSES.items()),
    Asked("beside-in-an-error", "/probe/in_library_line", (), "POST", {"text": unmarked(BESIDE_IN_AN_ERROR)}),
]


@pytest.fixture(scope="module")
def served(tmp_path_factory: pytest.TempPathFactory) -> Served:
    """``python -m app serve`` with the routes of tests/log_probe.py, and all it wrote."""
    directory = tmp_path_factory.mktemp("serve")
    settings = make_settings(directory)
    new_database(settings, FIRM)
    return serve(SERVE_WITH_PROBES, settings, directory, [*ORDINARY, *ADDRESSES, *ERRORS, *BESIDE])


def _logged_address(served: Served, case: str) -> str:
    """What the log has of the address asked for in one of MARKED_ADDRESSES, behind its case."""
    (line,) = re.findall(rf'"GET /api/clients/{case}(/\S+) HTTP/1.1" {served.answers[case]}\b', served.log)
    return str(line)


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


@pytest.mark.parametrize("case", BESIDE_IN_ADDRESSES)
def test_number_beside_others_in_an_address_never_reaches_the_log(served: Served, case: str) -> None:
    """Source: CLAUDE.md "Data protection" ("never sent to logs") and ISS-0077. Rules 6 and 7 in the address of a
    request, percent-encoded or not: no more than the last four digits of a number, and the rest as it came."""
    line = _logged_address(served, case)
    assert not wrong(BESIDE_IN_ADDRESSES[case], line), line


@pytest.mark.parametrize("case", UNDERSCORES_IN_ADDRESSES)
def test_number_with_underscores_in_an_address_never_reaches_the_log(served: Served, case: str) -> None:
    """Source: CLAUDE.md "Data protection" ("never sent to logs") and the user's decision of 2026-12-25 (ISS-0085). Rule 3
    in the address of a request, also with an encoded "_"; without the word the address is logged as it came."""
    line = _logged_address(served, case)
    assert not wrong(UNDERSCORES_IN_ADDRESSES[case], line), line


@pytest.mark.parametrize("case", BSB_IN_ADDRESSES)
def test_account_number_behind_a_bsb_in_an_address_never_reaches_the_log(served: Served, case: str) -> None:
    """Source: CLAUDE.md "Data protection" ("never sent to logs") and the user's decision of 2026-12-25 (ISS-0084). Rule 1
    in the address of a request, percent-encoded or not; a date behind a BSB is logged as it came."""
    line = _logged_address(served, case)
    assert not wrong(BSB_IN_ADDRESSES[case], line), line


@pytest.mark.parametrize("case", MORE_SPELLINGS_IN_ADDRESSES)
def test_number_in_more_spellings_in_an_address_never_reaches_the_log(served: Served, case: str) -> None:
    """Source: CLAUDE.md "Data protection" ("never sent to logs") and the user's decision of 2026-12-25 (ISS-0087). Rules 1
    and 3 in the address of a request, percent-encoded or not; a time and a part of a name are logged as they came."""
    line = _logged_address(served, case)
    assert not wrong(MORE_SPELLINGS_IN_ADDRESSES[case], line), line


@pytest.mark.parametrize("case", FIGURES_IN_ADDRESSES)
def test_figure_behind_an_account_number_in_an_address(served: Served, case: str) -> None:
    """Source: CLAUDE.md "Data protection" ("never sent to logs") and the user's decision of 2026-12-26 (ISS-0089). Rule 1 in
    the address of a request, percent-encoded or not: the number is masked, the figure and a ledger code are not."""
    line = _logged_address(served, case)
    assert not wrong(FIGURES_IN_ADDRESSES[case], line), line


def test_number_beside_others_in_an_error_never_reaches_the_log(served: Served) -> None:
    """Source: CLAUDE.md "Data protection" and ISS-0077. Rules 6 and 7 in a line that a library logs."""
    (line,) = re.findall(r"skipped a line it could not parse: (.+)", served.log)
    assert not wrong(BESIDE_IN_AN_ERROR, line), line


# -- long texts ------------------------------------------------------------------------------------

# How long a text is, and the seconds of computing it may take. The longest address uvicorn accepts is 65535 bytes;
# the short ones come first, so that a pattern that is far too slow fails here instead of running for hours.
CPU_SECONDS = {500: 1.0, 8_000: 2.0, 65_000: 10.0}
REPEATED = (
    *(" ", "_", "no ", "account ", "a/c ", "acc ", '="', "12 ", "1-", "\u00a0", "%C2%A0", r"\xa0"),
    *("tfn_", "tfn no ", "876_", "BSB ", "BSB/Acc ", "BSB 062-000, ", "\n"),
    *("tax file ", "tax_file_no", "aadhaar card ", "tfn(", "(", ","),
)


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


# Rows of digits in which a number may begin and end at every group. The last ones are numbers, dates and an ABN.
ROWS = (
    "123 ",
    "1234-",
    "123456 ",
    "1",
    "0 ",
    "2345 6789 1405 ",
    "876 544 226 ",
    "2026-09-14 ",
    "11 900 000 017 ",
    "876_549_360_",
    "tfn_876_549_379 ",
    "BSB 062-771, 12345771 ",
    "BSB 062-816: 12345816 1200 ",
    "BSB 062-887, 1234 5887 250,000 ",
    "account 12345888 15 Sep 2026 ",
    "1,200 ",
    "tax_file_number_876_549_825 ",
)


def test_long_row_of_digits_does_not_hold_up_the_server(harness: Harness) -> None:
    """Source: https://cwe.mitre.org/data/definitions/1333.html, as for the test above. Rule 6: where numbers can
    overlap, the time still grows with the length of the row, not with its square."""
    seed(harness)
    for length, allowed in CPU_SECONDS.items():
        for start in ("", "account no. "):
            for part in ROWS:
                long_text = start + part * (length // len(part)) + "z"
                began = time.process_time()
                task, _ = run_quoting(harness, Quoting([long_text]))
                assert time.process_time() - began < allowed, f"{part!r} repeated to {length} characters"
                assert len(task["result"]["missing"][0]) > length // 3
