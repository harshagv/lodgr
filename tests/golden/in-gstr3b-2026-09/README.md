# Golden dataset: in-gstr3b-2026-09

checked_by: null
checked_on: null

Status: **awaiting sign-off by a practising CA.** Team 1 built the sales register and worked out
every expected figure by hand on 2026-12-02 (arithmetic below). Until a named CA with membership
number sets `checked_by` and `checked_on`, treat every expected figure as unverified.

## What it models

One synthetic CA firm (`firm-returns-in`) and the same synthetic client as `in-reco-2026q2`,
**ZZZ Narmada Hardware Supplies** (`in-ret-narmada`, Karnataka, GSTIN `29ZZZFN4321K1ZH`, monthly
GSTR-3B filer), drafting **GSTR-3B for September 2026** (`return.draft_requested`, form `GSTR-3B`,
2026-09-01..2026-09-30), then taking it through dry run, review, approval and export. Interfaces:
`tests/m3_support.py`. Users (partner, managers, preparer, article, client, viewer) are synthetic
and listed in `tests/m3_support.py` (`PEOPLE_IN`; ICAI numbers starting 99 are invented).

| File | Used for | Origin |
|---|---|---|
| `documents/sales_register_2026-09.csv` | Table 3.1 | new, synthetic |
| `in-reco-2026q2/documents/purchase_register_2026-09.csv` | Table 4(A)(5) (via the M2 ITC match) | **reused** from M2, unchanged |
| `in-reco-2026q2/documents/gstr2b_092026.json` | Table 4(A)(5) | **reused** from M2, unchanged |

Customer GSTINs use the `ZZZ` PAN prefix with a valid GSTN check character. No PAN, Aadhaar or bank
number appears (the canary tests add fake ones to copies).

**Sales register layout** (Lodgr's chosen layout, the books side; no statutory format):
`Customer GSTIN,Customer Name,Document Type,Document Number,Document Date,Place of Supply,Supply
Type,Taxable Value,IGST,CGST,SGST,Cess,Total`; dates DD-MM-YYYY; Supply Type `Taxable`, `Zero
Rated`, `Nil Rated`, `Exempted` or `Non-GST`; blank Customer GSTIN = unregistered customer.

## Source rows

| Line | Customer | Supply type | Taxable | IGST | CGST | SGST | In Sept? |
|---|---|---|---|---|---|---|---|
| 2 | ZZZ Tungabhadra Builders 29ZZZCT7007G1ZL (B2B intra) | Taxable | 2,40,000.00 | 0.00 | 21,600.00 | 21,600.00 | yes |
| 3 | ZZZ Vaigai Constructions 33ZZZCV8008H1ZP (B2B inter, POS 33) | Taxable | 1,85,500.50 | 33,390.09 | 0.00 | 0.00 | yes |
| 4 | Walk-in customers (B2C summary, intra) | Taxable | 48,305.08 | 0.00 | 4,347.46 | 4,347.46 | yes |
| 5 | ZZZ Shimsha SEZ Developers 29ZZZFS9009J1Z3 (SEZ, LUT) | Zero Rated | 3,10,000.00 | 0.00 | 0.00 | 0.00 | yes |
| 6 | ZZZ Bhadra Interiors 29ZZZCB1010K1ZB (B2B intra) | Taxable | 15,432.10 | 0.00 | 1,388.89 | 1,388.89 | yes |
| 7 | Walk-in (nil-rated goods) | Nil Rated | 12,000.00 | - | - | - | yes |
| 8 | Walk-in (exempt goods) | Exempted | 4,500.00 | - | - | - | yes |
| 9 | Walk-in (non-GST goods) | Non-GST | 7,250.00 | - | - | - | yes |
| 10 | ZZZ Tungabhadra Builders, 30-08-2026 | Taxable | 50,000.00 | 0.00 | 4,500.00 | 4,500.00 | **no** (August) |
| 11 | ZZZ Bhadra Interiors, 01-10-2026 | Taxable | 20,000.00 | 0.00 | 1,800.00 | 1,800.00 | **no** (October) |

Cess is 0.00 on every row. Each row's Total = taxable + taxes (checked).

## Expected draft (`expected/gstr3b_draft.json`)

Mapping (rules `in.gst.gstr3b.table_3_1_{a,b,c,e}`, source: GSTN FAQs on GSTR-3B, question 6,
https://tutorial.gst.gov.in/userguide/returns/GSTR3B.htm): 3.1(a) = Taxable rows; 3.1(b) = Zero
Rated (GSTR-1 6A exports, 6B SEZ); 3.1(c) = Nil Rated + Exempted (GSTR-1 Table 8 columns 2-3);
3.1(e) = Non-GST (Table 8 column 4). Each row has the five columns of Table 3.1 (taxable value,
integrated, central, state/UT tax, cess), each the sum over that row's register lines, as
recorded; every cell's lineage lists all of that row's lines.

- **3.1(a)** taxable = 2,40,000.00 + 1,85,500.50 + 48,305.08 + 15,432.10 = **4,89,237.68**;
  IGST **33,390.09**; CGST = 21,600.00 + 4,347.46 + 1,388.89 = **27,336.35**; SGST **27,336.35**;
  cess 0.00. Lineage lines 2, 3, 4, 6.
- **3.1(b)** taxable **3,10,000.00**, all taxes 0.00 (supply under LUT). Lineage line 5.
- **3.1(c)** taxable = 12,000.00 + 4,500.00 = **16,500.00**, taxes 0.00. Lineage lines 7, 8.
- **3.1(e)** taxable **7,250.00**, taxes 0.00. Lineage line 9.
- **4(A)(5)** (rule `in.gst.gstr3b.table_4_a_5`) = the M2 eligible ITC of in-reco-2026q2 (matched
  invoices SS/26-27/0451, MT-7781, YD/26/3344 less matched credit note SS/CN/0032): IGST
  **46,400.00**, CGST **8,100.00**, SGST **8,100.00**, cess 0.00 (total 62,600.00). Lineage: the
  four matched pairs (register lines 2, 3, 5, 6 and GSTR-2B `b2b/0/inv/0`, `b2b/1/inv/0`,
  `b2b/5/inv/0`, `cdnr/0/nt/0`). The 20,222.21 on hold (amount mismatch, GSTIN mismatch, missing
  in GSTR-2B) is **not** claimed.

Not prepared in this pass (named in `not_prepared`, never shown as 0.00): 3.1(d) inward reverse
charge (the register has no reverse-charge column), 3.1.1, 3.2, 4(A)(1)-(4), 4(B)(1), 4(B)(2),
4(C), 4(D)(1), 4(D)(2), 5, 5.1, 6.1 (payment of tax and ITC set-off).

## Expected export (`expected/gstr3b_export.json`)

The JSON export for the approved version, with `return_id`/`version` replaced by placeholders and
each figure's `label`, the `notice` and `not_prepared` left out (the tests check those
separately). `submitted_to_portal` is `false`: Lodgr exports, the human uploads.

## ISS-0038 variants (added 2026-12-07, awaiting CA sign-off)

Two copies of the sales register with lines appended after line 11 (lines 2-11 unchanged); the
tests upload each in place of `sales_register_2026-09.csv`.

`documents/sales_register_2026-09_notes.csv` (credit and debit notes in Table 3.1):

| Line | Document | Supply type | Date | Taxable | IGST | CGST | SGST | Effect in September |
|---|---|---|---|---|---|---|---|---|
| 12 | Credit Note NHS/CN/0011, Tungabhadra Builders (intra) | Taxable | 18-09-2026 | 10,000.00 | 0.00 | 900.00 | 900.00 | 3.1(a) minus |
| 13 | Debit Note NHS/DN/0004, Vaigai Constructions (POS 33) | Taxable | 25-09-2026 | 5,000.00 | 900.00 | 0.00 | 0.00 | 3.1(a) plus |
| 14 | Credit Note NHS/CN/0012, Bhadra Interiors | Taxable | 02-10-2026 | 1,000.00 | 0.00 | 90.00 | 90.00 | none (October) |
| 15 | Credit Note NHS/CN/0013, Shimsha SEZ Developers (LUT) | Zero Rated | 28-09-2026 | 10,000.00 | 0.00 | 0.00 | 0.00 | 3.1(b) minus |

- **3.1(a)** taxable 4,89,237.68 - 10,000.00 + 5,000.00 = **4,84,237.68**; IGST 33,390.09 +
  900.00 = **34,290.09**; CGST = SGST 27,336.35 - 900.00 = **26,436.35**; cess 0.00. Lineage
  lines 2, 3, 4, 6, 12, 13.
- **3.1(b)** 3,10,000.00 - 10,000.00 = **3,00,000.00**, taxes 0.00. Lineage lines 5, 15.
- 3.1(c), 3.1(e), 4(A)(5) as above.

Sources: CGST Act s.34(2), s.34(4) (a note is declared in the return for the month in which it is
issued); GSTN FAQs on GSTR-3B question 6 (3.1(a) and 3.1(b) include GSTR-1 9A, 9B, 9C; negative
values may arise due to credit notes). Rules `in.gst.gstr3b.table_3_1_a` / `_b` notes updated.

`documents/sales_register_2026-09_pos.csv` (tax head vs place of supply; the client's GSTIN
29ZZZFN4321K1ZH puts the supplier in Karnataka, 29):

| Line | Customer | POS | Taxable | IGST | CGST | SGST | Check |
|---|---|---|---|---|---|---|---|
| 12 | ZZZ Kabini Traders 29ZZZCK2020L1ZW | 29 | 10,000.00 | 1,800.00 | 0.00 | 0.00 | IGST on an intra-State supply: **flag** on 3.1(a).integrated_tax |
| 13 | ZZZ Palar Agencies 33ZZZFP3030M1ZQ | 33 | 5,000.00 | 0.00 | 450.00 | 450.00 | CGST/SGST on an inter-State supply: **flag** on 3.1(a).central_tax and .state_ut_tax |

Source: IGST Act s.7(1) and s.8(1). Lines 2-11 fit their place of supply (the SEZ line 5 carries
no tax) and are never flagged.

**Rulings a CA must give:** whether a note against an invoice of an earlier return period needs
anything beyond s.34 timing (e.g. the s.34(2) proviso on incidence passed on), and whether a
place-of-supply mismatch leaves the 3.1(a) figure computed with the flag or makes it unknown (the
test pins only the flag).

## Several sales registers for one month (ISS-0105, added 2026-12-31, awaiting CA sign-off)

The user decided on 2026-12-31 that several sales registers for one month are added up. The rules are in
`tests/scenarios/in/test_sales_registers_in.py`; the examples here have the numbers its cases name. The client is the
same; its shops are in Hosur Road and in Peenya, each with an invoice series of its own. The three files are
`documents/sales_register_2026-09_{hosur-road,peenya,both-branches}.csv`, the figures
`expected/table_3_1_several_registers.json`. Cess is 0.00 on every row, and each Total is taxable + taxes.

| Hosur Road, line | Document, date | Customer | Supply type | Taxable | IGST | CGST | SGST |
|---|---|---|---|---|---|---|---|
| 2 | HSR/0101, 02-09 | Tungabhadra Builders | Taxable | 60,000.00 | 0.00 | 5,400.00 | 5,400.00 |
| 3 | HSR/0102, 04-09 | Yamuna Fittings (07, Delhi) | Taxable 18% | 1,00,000.00 | 18,000.00 | 0.00 | 0.00 |
| 4 | HSR/0102, its second rate | the same | Taxable 5% | 40,000.00 | 2,000.00 | 0.00 | 0.00 |
| 5 | HSR/0103, 18-09 | Shimsha SEZ Developers (LUT) | Zero Rated | 75,000.00 | 0.00 | 0.00 | 0.00 |
| 6 | HSR/CASH/09, 30-09 | cash sales of the month | Taxable | 20,000.00 | 0.00 | 1,800.00 | 1,800.00 |
| 7 | HSR/0099, **31-08** | Tungabhadra Builders | Taxable | 10,000.00 | 0.00 | 900.00 | 900.00 |

| Peenya, line | Document, date | Customer | Supply type | Taxable | IGST | CGST | SGST |
|---|---|---|---|---|---|---|---|
| 2 | PNY/0101, 02-09 | Bhadra Interiors | Taxable | 50,000.00 | 0.00 | 4,500.00 | 4,500.00 |
| 3 | PNY/0102, 21-09 | Tungabhadra Builders | Taxable | 12,345.60 | 0.00 | 1,111.10 | 1,111.10 |
| 4 | PNY/CASH/09, 30-09 | cash sales of the month | Taxable | 30,000.00 | 0.00 | 2,700.00 | 2,700.00 |
| 5 | PNY/NIL/09, 30-09 | nil-rated goods | Nil Rated | 8,000.00 | 0.00 | 0.00 | 0.00 |
| 6 | PNY/EXM/09, 30-09 | exempt goods | Exempted | 1,500.00 | 0.00 | 0.00 | 0.00 |
| 7 | PNY/NGS/09, 30-09 | non-GST goods | Non-GST | 2,250.00 | 0.00 | 0.00 | 0.00 |
| 8 | PNY/0110, **01-10** | Bhadra Interiors | Taxable | 7,000.00 | 0.00 | 630.00 | 630.00 |

August's and October's line are not in September. `both-branches` has all 13 lines in one file, by date.

- **Hosur Road.** 3.1(a) taxable 60,000.00 + 1,00,000.00 + 40,000.00 + 20,000.00 = **2,20,000.00**; IGST 18,000.00 +
  2,000.00 = **20,000.00**; CGST = SGST 5,400.00 + 1,800.00 = **7,200.00**. 3.1(b) **75,000.00**. 3.1(c), 3.1(e) 0.00.
- **Peenya.** 3.1(a) taxable 50,000.00 + 12,345.60 + 30,000.00 = **92,345.60**; IGST 0.00; CGST = SGST 4,500.00 + 1,111.10 +
  2,700.00 = **8,311.10**. 3.1(b) 0.00. 3.1(c) 8,000.00 + 1,500.00 = **9,500.00**. 3.1(e) **2,250.00**.
- **Both.** 3.1(a) taxable 2,20,000.00 + 92,345.60 = **3,12,345.60**; IGST **20,000.00**; CGST = SGST 7,200.00 + 8,311.10 =
  **15,511.10**. 3.1(b) **75,000.00**. 3.1(c) **9,500.00**. 3.1(e) **2,250.00**.

| | Uploaded, in any order | Table 3.1 | Why |
|---|---|---|---|
| 1 | Hosur Road and Peenya | **both added** | no document in common |
| 2 | Hosur Road, a copy of it saved again, and Peenya | **both added**, the copy left out | the copy says the same of every invoice. Counted twice, 3.1(a) would be 5,32,345.60 |
| 3 | Hosur Road, Peenya, and the month of both | **both added**, each document once | the month is what the two are together |
| 4 | Hosur Road, and the same with one cell of one invoice changed (say 60,000.01 for 60,000.00) | **unknown** | one of the two is wrong, and only the firm knows which |
| 5 | Hosur Road, and Peenya with its two invoices numbered HSR/0101 and HSR/0102 | **unknown** | one number for two sales. Taken for one sale each, Peenya's CGST and SGST of 4,500.00 + 1,111.10 = 5,611.10 each would be missing |
| 6 | Hosur Road, and the same without HSR/0103 | **unknown** | booked later, or cancelled since: 3.1(b) is 75,000.00 or 0.00 |
| 6 | Hosur Road and the month of both, without Peenya's file | **unknown** | as above, for Peenya's 6 lines |
| 6 | the month of both, the same without HSR/0103, and the same without PNY/0102 | **unknown** | three states of one month, not parts of it: either may have been cancelled |
| 6 | Hosur Road and Peenya, and the same month in two halves: to 15 September, and from the 16th | **unknown**, all four named | every sale is on two files, but no file has all that another has. The halves are 3.1(a) taxable 2,50,000.00 and 62,345.60, CGST = SGST 9,900.00 and 5,611.10. With the two halves withdrawn, or the two shops: **both**, as above |
| 7 | Hosur Road and Peenya, both with CASH/09 for the cash sales, or with no number | **unknown** | two shops, or one total and its correction. With 20,000.00 on both: one amount or two, 3,600.00 of tax |
| 7 | a file with nothing but one cash line, rent of 15,000.00 + 1,350.00 + 1,350.00, uploaded twice | **unknown** | two shops let at one rent, or one file twice: 2,700.00 of tax. With one invoice to a registered customer in it, of any month, it can only be the same file: counted once |
| 8 | two registers with other numbers, but signs of one sale | **unknown** | 0041 and 41; one customer, day and amount under two numbers; half the lines alike; four bills of 1,000.00 to 4,000.00 and one line of 10,000.00 |
| 9 | Hosur Road and Peenya with sales that are only alike in part | **all added** | 3.1(a) taxable 3,12,345.60 + 3 x 1,000.00 + 60,000.00 + 60,000.01 = **4,35,345.61**; CGST = SGST 15,511.10 + 3 x 90.00 + 2 x 5,400.00 = **26,581.10** |
| 10 | one register, with an invoice booked twice and lines without a number | **summed as it is** | 1,000.00 + 1,000.00 + 2,000.00 + 3,000.00 + 4,000.00 = **11,000.00**; CGST = SGST 9% = **990.00** |
| 11 | the shop below, a copy of it saved again, and Hosur Road | **both added**, the copy left out | six different day totals prove one register. 3.1(a) taxable 2,20,000.00 + 4,350.00 = **2,24,350.00**; CGST = SGST 7,200.00 + 391.50 = **7,591.50** |
| 12 | the shop with 1,000.00 for 1,250.00 on the 23rd, and a copy of it saved again | **unknown** | five different day totals on six days (4,100.00 in all) are not enough |
| 12 | a building's rents, seven flats at 5,000.00 to 11,000.00, all on the 1st, and the same again | **unknown** | one day, so one total: a second building may have the same rents, and its tax would be missing |
| 12 | two shops with bills of their own, and CASH/09 of 20,000.00 on both | **unknown** | that line is all they have in common |

**A shop that sells to consumers** (11 and 12): bills 1 to 9, no customer GSTIN, 18% (CGST 9%, SGST 9%). Bills like these prove
that two files are one register when their days come to six or more different totals.

| Day | Bills | The day's total |
|---|---|---|
| 03-09 | 250.00 | 250.00 |
| 05-09 | 400.00 | 400.00 |
| 09-09 | 1,000.00 | 1,000.00 |
| 12-09 | 250.00 + 400.00 | 650.00 |
| 18-09 | 400.00 + 400.00 | 800.00 |
| 23-09 | 1,000.00 + 250.00 | 1,250.00 |
| | nine bills | **4,350.00**, CGST = SGST **391.50** |

**What the firm does then** (added 2026-12-31; `tests/scenarios/in/test_sales_registers_in.py` item 12). A register with a mistake is
corrected and uploaded again first, and only then is the old one withdrawn. A register is withdrawn without a new one only if
every sale on it that counts is also on a register that stays. "Withdraw the wrong one" alone is not enough: in the first example
it leaves Hosur Road's sales only, 2,20,000.00 with CGST = SGST 7,200.00, and 2 x 8,311.10 = 16,622.20 of tax is missing.

| Uploaded | What the firm does | Table 3.1 |
|---|---|---|
| Hosur Road, and Peenya with HSR/0101 typed for PNY/0101 | uploads Peenya corrected, then withdraws the wrong one | **both**; October, from the corrected register's last line: 3.1(a) taxable **7,000.00**, CGST = SGST **630.00** |
| Hosur Road with 60,000.01 for 60,000.00, an old export; and Hosur Road | withdraws the old one: each of its sales is on the other | **Hosur Road** |
| Hosur Road and Peenya, both with CASH/09 for the cash sales | uploads one register with each sale of the two once, then withdraws the two | **both** |
| Hosur Road, and Peenya with HSR/0101 on it as well, or the same invoice as PNY/0103 | uploads Peenya without it, then withdraws the wrong one | **both** |
| the month to 18 September, and from the 18th (HSR/0103 is on both) | uploads the second part from the 19th, then withdraws the wrong one | **both** |
| Hosur Road and the month of both | withdraws Hosur Road: each of its sales is on the month | **both** |
| Hosur Road, and the same exported once more after HSR/0103 was cancelled | withdraws the first one: what only it has does not count | **Hosur Road**, but 3.1(b) **0.00** |
| HSR/0101 and four bills of 1,000.00 to 4,000.00; PNY/0101 and one line of 10,000.00 for the four | uploads the second without that line, then withdraws the wrong one | 3.1(a) taxable 60,000.00 + 10,000.00 + 50,000.00 = **1,20,000.00**; CGST = SGST 5,400.00 + 900.00 + 4,500.00 = **10,800.00** |
| the four bills alone; PNY/0101 and the line for the four | withdraws the bills: they are all in that line | 50,000.00 + 10,000.00 = **60,000.00**; 4,500.00 + 900.00 = **5,400.00** |
| HSR/0101 on one copy of Hosur Road and hsr/0101 on the other, counted once, but really two sales of 60,000.00 | numbers the second HSR/0104, uploads one register with each sale once, then withdraws the two | 2,20,000.00 + 60,000.00 = **2,80,000.00**; 7,200.00 + 5,400.00 = **12,600.00** |

Table 4(A)(5) does not depend on any of this. The golden register split into two files (its lines 2-5 and 6-11) gives
`expected/gstr3b_draft.json` unchanged.

Sources: CGST Rules rule 46(b), 49(b) and 53(1A)(c): the number of an invoice, a bill of supply or a note is "unique for a
financial year" (read 2026-12-31 on https://taxinformation.cbic.gov.in, addresses in the test file).

## Judgements a CA must confirm

1. 4(A)(5) claims only ITC on which the books and GSTR-2B agree exactly; the portal would
   auto-populate all of GSTR-2B (77,224.21). The preparer may decide otherwise; Lodgr flags it.
2. The B2C summary row (line 4) is one register line for many walk-in sales; 3.1(a) includes it.
3. The SEZ supply under LUT goes in 3.1(b) with taxable value only.
4. Several sales registers: one number on two of them with different contents is taken for a mistake in one of them,
   because the shops of one GSTIN must not give a number twice in a financial year.
