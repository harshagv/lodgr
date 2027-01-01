# Golden dataset: in-gstr1-2026-09

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CA.** Team 1 made the two sales registers and worked out every expected row and figure by
hand on 2027-01-01 (arithmetic below). Until a named CA with membership number sets `checked_by` and `checked_on`, treat every expected
figure as unverified.

## What it models

The client of `in-gstr3b-2026-09`, **ZZZ Narmada Hardware Supplies** (`in-ret-narmada`, Karnataka, GSTIN `29ZZZFN4321K1ZH`, files monthly;
see `clients.json` there), and its **GSTR-1 for September 2026** (`return.draft_requested`, form `GSTR-1`, 2026-09-01..2026-09-30). The
rules are in the docstrings of `tests/scenarios/in/test_gstr1_draft_in.py` and `test_gstr1_sign_off_in.py`.

| File | Used for |
|---|---|
| `documents/sales_register_2026-09.csv` | lines 2 to 11 of the GSTR-3B's golden register, word for word, and lines 12 to 20, so that every table that is drafted has a sale |
| `documents/sales_register_2026-09_notes.csv` | the same, and lines 21 to 24: credit and debit notes to registered customers |
| `expected/gstr1_draft.json`, `expected/gstr1_draft_notes.json` | the totals, the rows and the tables that are not prepared, one file for each register |

The layout is Lodgr's own, as in `in-gstr3b-2026-09`. GSTINs have the `ZZZ` PAN prefix and a valid check character. There is no PAN,
Aadhaar or bank number in the files (the canary tests put made-up ones into registers of their own).

## Every line and where it goes

| Line | Customer | Number | Taxable | IGST | CGST | SGST | Goes to, and why |
|---|---|---|---|---|---|---|---|
| 2 | Tungabhadra Builders 29ZZZCT7007G1ZL | 0301 | 2,40,000.00 | 0.00 | 21,600.00 | 21,600.00 | 4A, 18%: registered |
| 3 | Vaigai Constructions 33ZZZCV8008H1ZP | 0302 | 1,85,500.50 | 33,390.09 | 0.00 | 0.00 | 4A, 18%: registered, in Tamil Nadu |
| 4 | cash sales | B2C/09-2026 | 48,305.08 | 0.00 | 4,347.46 | 4,347.46 | 7A, Karnataka, 18%: consumers at home |
| 5 | Shimsha SEZ Developers 29ZZZFS9009J1Z3 | 0303 | 3,10,000.00 | 0.00 | 0.00 | 0.00 | 6B: zero rated, with a GSTIN |
| 6 | Bhadra Interiors 29ZZZCB1010K1ZB | 0304 | 15,432.10 | 0.00 | 1,388.89 | 1,388.89 | 4A, 18% |
| 7 | nil-rated goods | NIL/09-2026 | 12,000.00 | 0.00 | 0.00 | 0.00 | 8D nil rated: unregistered, at home |
| 8 | exempt goods | EXM/09-2026 | 4,500.00 | 0.00 | 0.00 | 0.00 | 8D exempted |
| 9 | non-GST goods | NGS/09-2026 | 7,250.00 | 0.00 | 0.00 | 0.00 | 8D non-GST |
| 10 | Tungabhadra Builders, 30-08-2026 | 0287 | 50,000.00 | 0.00 | 4,500.00 | 4,500.00 | **nowhere:** August |
| 11 | Bhadra Interiors, 01-10-2026 | 0305 | 20,000.00 | 0.00 | 1,800.00 | 1,800.00 | **nowhere:** October |
| 12 | Vaigai Constructions | 0306 | 1,00,000.00 | 18,000.00 | 0.00 | 0.00 | 4A, 18%: first rate of the invoice |
| 13 | Vaigai Constructions | 0306 | 40,000.00 | 2,000.00 | 0.00 | 0.00 | 4A, 5%: second rate of the same invoice |
| 14 | Meenachil Homestay, no GSTIN | 0307 | 90,000.00 | 16,200.00 | 0.00 | 0.00 | 5, Kerala, 18%: the invoice is 1,06,200.00, above 1,00,000.00 |
| 15 | Pamba Cottage, no GSTIN | 0308 | 20,000.00 | 3,600.00 | 0.00 | 0.00 | 7B, Kerala, 18%: 23,600.00 is not above it |
| 16 | Pamba Cottage, no GSTIN | 0309 | 8,000.00 | 400.00 | 0.00 | 0.00 | 7B, Kerala, 5% |
| 17 | Noyyal Studio, no GSTIN | 0310 | 5,000.00 | 900.00 | 0.00 | 0.00 | 7B, Tamil Nadu, 18% |
| 18 | Kallada Stores, no GSTIN | 0311 | 2,500.50 | 450.09 | 0.00 | 0.00 | 7B, Kerala, 18%: one row with line 15 |
| 19 | cash sales at 5% | B2C5/09-2026 | 12,000.00 | 0.00 | 300.00 | 300.00 | 7A, Karnataka, 5% |
| 20 | Mahaweli Trading, abroad | 0312 | 1,50,000.00 | 0.00 | 0.00 | 0.00 | 6A: zero rated, no GSTIN |
| 21 | Tungabhadra Builders, Credit Note | CN/0011 | 10,000.00 | 0.00 | 900.00 | 900.00 | 9B credit notes, 18% |
| 22 | Vaigai Constructions, Debit Note | DN/0004 | 5,000.00 | 900.00 | 0.00 | 0.00 | 9B debit notes, 18% |
| 23 | Bhadra Interiors, Credit Note, 02-10-2026 | CN/0012 | 1,000.00 | 0.00 | 90.00 | 90.00 | **nowhere:** October |
| 24 | Shimsha SEZ Developers, Credit Note | CN/0013 | 10,000.00 | 0.00 | 0.00 | 0.00 | 9B credit notes, zero rated |

Every number begins with `NHS/`, those of four digits with `NHS/26-27/`. Cess is 0.00 on every line, and each Total is the sum of its line.

**The rate** is not in the register. It is the one at which the tax comes out: line 3, 1,85,500.50 x 18% = 33,390.09, exactly; line 4,
48,305.08 x 9% = 4,347.4572, written 4,347.46; line 6, 15,432.10 x 9% = 1,388.889, written 1,388.89; line 18, 2,500.50 x 18% = 450.09; line 13,
40,000.00 x 5% = 2,000.00. All others come out to the paisa as well. None is off by 0.01 or more, so the draft has no note about rounding.

**The value of an invoice** is the sum of its lines with their taxes: 0306 is 1,18,000.00 + 42,000.00 = **1,60,000.00**, on both of its rows.

## The totals (`expected/gstr1_draft.json`)

| Table | Taxable | IGST | CGST = SGST |
|---|---|---|---|
| 4A | 2,40,000.00 + 1,85,500.50 + 15,432.10 + 1,00,000.00 + 40,000.00 = **5,80,932.60** | 33,390.09 + 18,000.00 + 2,000.00 = **53,390.09** | 21,600.00 + 1,388.89 = **22,988.89** |
| 5 | **90,000.00** | **16,200.00** | |
| 6A | **1,50,000.00** | **0.00** | |
| 6B | **3,10,000.00** | **0.00** | |
| 7A | 48,305.08 + 12,000.00 = **60,305.08** | | 4,347.46 + 300.00 = **4,647.46** |
| 7B | 22,500.50 + 8,000.00 + 5,000.00 = **35,500.50** | 4,050.09 + 400.00 + 900.00 = **5,350.09** | |
| 8 | nil rated **12,000.00**, exempted **4,500.00**, non-GST **7,250.00** | | |
| 9B | 0.00 | 0.00 | 0.00 |

In 7B Kerala at 18% is one row: 20,000.00 + 2,500.50 = 22,500.50, IGST 3,600.00 + 450.09 = 4,050.09.
16 rows: 4A five, 5, 6A and 6B one each, 7A two, 7B three, 8D three.

Notes of the draft: `taken_as_one_invoice` (line 14), `details_to_add` (lines 5 and 20: no rate; for the export also port code and shipping
bill). Lines 10 and 11, of other months, are in `made_from` (`outside_period`: 2 lines, 70,000.00).

Not prepared, each with its reason and never as 0.00: 4B, 6C, 9A, 9C, 10, 11, 12, 13, 14, 14A, 15 and 15A.

The same register dated in March 2027 gives the same totals and rows. Dated in April 2027 it gives none
(`tests/scenarios/in/test_forms_from_april_2027_in.py`).

## Beside the GSTR-3B of the same register

| GSTR-3B | from the GSTR-1 | |
|---|---|---|
| 3.1(a) taxable | 5,80,932.60 + 90,000.00 + 60,305.08 + 35,500.50 | **7,66,738.18** |
| 3.1(a) IGST | 53,390.09 + 16,200.00 + 5,350.09 | **74,940.18** |
| 3.1(a) CGST = SGST | 22,988.89 + 4,647.46 | **27,636.35** |
| 3.1(b) taxable | 1,50,000.00 + 3,10,000.00 | **4,60,000.00** |
| 3.1(c) | 12,000.00 + 4,500.00 | **16,500.00** |
| 3.1(e) | 7,250.00 | **7,250.00** |

Without lines 12 to 20 these are the figures of `in-gstr3b-2026-09`: 3.1(a) 4,89,237.68 + (1,00,000.00 + 40,000.00 + 90,000.00 + 20,000.00 +
8,000.00 + 5,000.00 + 2,500.50 + 12,000.00) = 4,89,237.68 + 2,77,500.50 = 7,66,738.18. Source of the assignment: GSTN, FAQs on GSTR-3B, question 6
(`packs/in/gst/gstr3b_tables/table_3_1_a.yaml`).

## With notes (`expected/gstr1_draft_notes.json`)

The rows and totals above, and three rows in 9B:

- credit notes: taxable 10,000.00 + 10,000.00 = **20,000.00**, CGST **900.00**, SGST **900.00**;
- debit notes: taxable **5,000.00**, IGST **900.00**.

They are listed and not netted. What a credit note does to the GSTR-3B is a question for a CA (ISS-0038); until it is answered the GSTR-3B
has no 3.1(a) and no 3.1(b) for this register, and the GSTR-1 does not answer it either. `details_to_add` is about line 24 as well now, and
`made_from` has three lines of other months (2 of sales and a credit note: 70,000.00 - 1,000.00 = 69,000.00).

## What a CA should look at

1. The table of each line above.
2. The value of an invoice is the sum of its lines. The printed invoice may have been rounded off, and then it is open which of the two
   counts at the limit of Table 5, 1,00,000.00. No invoice here is near it.
3. An export without tax has no rate in this return; the register does not say the rate of the goods.
4. Credit notes are in 9B with their own date, whatever the invoice they belong to (CGST Act s.34(2) has a time limit that Lodgr does not check).
