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

The same documents dated in March 2027 give the same 24 figures. Dated in April 2027 they give none: the table rules end with March 2027, as a
changed form is planned for the returns after it (`tests/scenarios/in/test_forms_from_april_2027_in.py`; the user's decision of 2027-01-02).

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

## Dates that look wrong (ISS-0145, added 2027-01-01, decided by the user, awaiting CA sign-off)

A spreadsheet that reads dates month first takes `02-09-2026` for 9 February. Saved as DD-MM-YYYY again, which is all that Lodgr reads, the
date is `09-02-2026`. `18-09-2026` stays, as there is no month 18. So the sales from the 1st to the 12th leave September's return, but for
those of the 9th, and sales on the 9th of another month come into it. Rules and cases:
`tests/scenarios/in/test_register_dates_in.py`. The first figure of the table has the red flag `dates_look_wrong`, which cites the lines that the other date
would bring into the return or take out of it. **No figure changes because of it.** The tests build the files from the documents here and in the next
section; where nothing else is said a line is 1,000.00, CGST = SGST 90.00. Hosur Road's sales of September, and what becomes of their dates:

    HSR/0101, 02-09-2026, 60,000.00      09-02-2026      HSR/0103, 18-09-2026, 75,000.00 zero-rated  18-09-2026
    HSR/0102, 04-09-2026, 1,40,000.00    09-04-2026      cash sales, 30-09-2026, 20,000.00           30-09-2026

| | Uploaded | Draft for September | Why |
|---|---|---|---|
| 41 | the golden sales and purchase registers, both exchanged, and the golden GSTR-2B | 3.1(a) 48,305.08 + 15,432.10 = **63,737.18** / 0.00 / **5,736.35** / **5,736.35**, 3.1(b) **0.00**, 4(A)(5) **1,400.00 / -900.00 / -900.00** / 0.00. Flags: lines 2, 3 and 5 of the sales, 2 to 4 of the purchases | those are the lines from the 3rd to the 12th. In place of 4,89,237.68 / 33,390.09 / 27,336.35 / 27,336.35 that is 33,390.09 + 2 x 21,600.00 = **76,590.09** of tax too little, and 45,000.00 + 2 x 9,000.00 = 63,000.00 of credit |
| 42 | a shop with a sale on each day from 1 April to 9 October; the same exchanged | **30,000.00**, CGST = SGST 2,700.00, no flag; exchanged **25,000.00** and 2,250.00, a flag for 17 lines | the eleven sales of 1 to 12 September but the 9th are gone, and the six of 9 April, May, June, July, August and October are there. The 9 September is the same both ways |
| 43 | the register of 42, of which only the lines of September were exchanged | **19,000.00** and 1,710.00, a flag for the same 17 lines | eleven sales are gone and none has come. The six lines on the 9th of another month are right, but look like the eleven |
| 44 | small registers | flagged: the second of 18-09 and 09-02; the last three of 18-09, 09-02, 09-04 and 05-09. Not flagged: 18-09, 09-02 and 05-09; 16-09, 18-09, 25-09, 20-05 and 09-05; 03-09 and 08-09 alone | a date after the 12th reads one way only. 09-02 belongs to September if that month has more than three times as many of these as January, February and March each. 05-09 speaks against it: it is where the others are |
| 45 | a register from April on with a sale on the 2nd, 9th and 20th of each month, exchanged | September **7,000.00** and 630.00 in place of 3,000.00 and 270.00; August **1,000.00** and 90.00 in place of 3,000.00 and 270.00; July to September 9,000.00, which is right, but for three sales of other months that stand for three of these | 09-04 to 09-08 are 4 to 8 September now, and 02-09 is 9 February. So a return can also come out too high: here 2 x 360.00 = **720.00** of tax |
| 46 | Hosur Road's register as it is and exchanged | **no figure**, both named, as ever with registers that do not fit; the flag cites lines 2 to 4 of the exchanged one. That one withdrawn: **2,20,000.00 / 20,000.00 / 7,200.00 / 7,200.00**, no flag | by itself the exchanged one gives 20,000.00 / 0.00 / 1,800.00 / 1,800.00, so 20,000.00 + 2 x 5,400.00 = **30,800.00** of tax is missing |
| 47 | registers with a line of another year | flagged: 02-09-2062 and 18-09-2025 beside 05-09, 18-09 and 25-09; the one line of this September in a register of September 2025; a purchase of 18-09-2027; two lines of 18-09, 25-09, 09-02 and 21-09-2027, the one exchanged and the other of another year. Not flagged: a register from September 2025 to September 2026; a purchase of 15-09-2025; two days of 2027 beside two of 2026 | in January a date typed without its year gets the new one. A bill can come a year late, but not a year early |
| 48 | Hosur Road's register, and a small branch's with two sales of 3 and 5 September, exchanged | **2,20,000.00 / 20,000.00 / 7,200.00 / 7,200.00**, with a flag for the two lines. The right one in its place: **2,22,000.00 / 20,000.00 / 7,380.00 / 7,380.00**, no flag | the small one has no date after the 12th to compare with, but Hosur Road's are all of August and September |
| 49 | after the golden draft: two registers of August, the second exchanged and with a sale of 3 September in it (09-03-2026) | `expected/gstr3b_draft.json`. `later_documents` lists the second; drafted again: the same figures, and a flag for that line | neither has a line of September as it stands |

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
| 6a | what two registers that do not fit have in common, which a firm is told (2027-01-02): (1) Hosur Road, and Peenya with Hosur Road's HSR/0101 on it as well, written hsr/0101; (2) Hosur Road, Peenya and the month of both without PNY/0102; (3) the four files of the row above | **unknown** | (1) 1 document: HSR/0101. (2) Peenya and the month 5: PNY/0101, and PNY/CASH/09, PNY/NIL/09, PNY/EXM/09 and PNY/NGS/09 of the 30th; Hosur Road fits with both. (3) Hosur Road and the first half 2: HSR/0101, HSR/0102; Hosur Road and the second half 2: HSR/0103, HSR/CASH/09; Peenya and the first half 1: PNY/0101; Peenya and the second half 5: PNY/0102 and the four of the 30th |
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

**The same sales in another form** (13 to 31, added 2027-01-01, awaiting CA sign-off). Registers without a document in
common can have the same sales all the same: under other numbers, or a month's bills in one line of the books. The files
do not show it for certain, so there is no figure, and the files are named (rule 6 of the test file). The user was shown
13 to 15 on 2026-12-31, 15 without the three registers beside it.

*The counter* of these examples has twelve bills to people, one on every second day from 2 to 24 September, at 18%:
300.00, 350.00 and so on to 850.00, together 12 x 575.00 = **6,900.00**, CGST = SGST **621.00**. The first five come to
2,000.00, the other seven to 4,900.00. Its books have one line for them, CASH/09 of 30 September, and two invoices to
Bhadra Interiors: taxable 40,000.00 + 30,000.00 + 6,900.00 = **76,900.00**, CGST = SGST 3,600.00 + 2,700.00 + 621.00 =
**6,921.00**.

| | Uploaded, in any order | Table 3.1 | Why |
|---|---|---|---|
| 13 | the invoices of both shops to registered customers, from two programs: HSR/0101 and State 29 in one, H0101 and 29-Karnataka in the other | **unknown** | Right: 3.1(a) taxable 60,000.00 + 1,40,000.00 + 50,000.00 + 12,345.60 = 2,62,345.60; IGST 20,000.00; CGST = SGST 5,400.00 + 4,500.00 + 1,111.10 = 11,011.10; tax 20,000.00 + 2 x 11,011.10 = 42,022.20. Counted twice the tax would be **84,044.40** |
| 14 | the counter's bills, and its books with 6,900.01 in the cash line | **unknown** | Right: tax 2 x 6,921.00 = 13,842.00. Counted twice: 13,842.00 + 2 x 621.00 = **15,084.00** |
| 15 | the first five bills as one counter, the other seven as a second, and the books with one line for both; beside them Hosur Road, a shop that was closed (0.00) and a kiosk with one sale of 4.00 | **unknown**, naming the two counters and the books | as 14. With the kiosk they come to within 5.00 of the books' line as well, but they do so without it |
| 16 | 10,000.00 to Tungabhadra Builders and 5,000.00 to Yamuna Fittings (IGST 900.00, cess 50.00) from two programs, with other numbers and dates; the second with 5.00 more in each of the five columns | **unknown** | 5.00 may be rounding. With 5.01 more in one column **both are added**, for example taxable 15,000.00 + 15,005.01 = 30,005.01 |
| 17 | 40 bills of a kiosk at 100.00, and books with 4,010.00 for them in one line or two; or the same 40 bills at 100.25 from a second program | **unknown** | tills cut the tax off on every article: 0.25 for each bill, 40 x 0.25 = 10.00. With 4,010.01 in the books **both are added** |
| 17 | 600 bills of 10.00, and 400 bills of another shop that come to 6,006.00 | **unknown** | neither can be the total of the other, nor a copy, so it is 0.01 for each line, 600 x 0.01 = 6.00. With 6,006.01 **both are added**: 6,000.00 + 6,006.01 = **12,006.01** |
| 18 | the invoices of both shops to registered customers, and the office's list with one line for each customer, dated the 30th | **unknown** | 72,345.60 + 1,40,000.00 + 50,000.00 = 2,62,345.60 and 75,000.00 in 3.1(b): the list is what the two shops have together |
| 19 | the counter's bills, and books that have nil-rated goods and an export without a GSTIN as well | **unknown** | lines without a GSTIN are added up for each supply type |
| 19 | three bills of exempt milk, 9,500.00, and Peenya, with 8,000.00 of nil-rated and 1,500.00 of exempt goods | **unknown** | nil-rated and exempt goods are one row, 3.1(c) |
| 19 | one cash line of 20,000.00 in each of two registers, dated the 30th and the 29th | **unknown** | one shop's month from two programs, or two shops |
| 19 | four bills, 10,000.00 together, and a credit note of 1,000.00, and books with one line of 9,000.00 | **unknown** | a credit note takes away |
| 19 | the counter's bills and two to firms, 6,900.00 + 3,000.00 + 2,100.00 = 12,000.00; the books with 6,150.00 to the 15th and 5,850.00 to the 30th | **unknown** | the books have all of the till in two lines, also its bills to firms |
| 19 | the counter's bills and five of nil-rated milk for 300.00 each; books that have the other sales by week beside one of 5,050.00, and the milk in one line of 1,500.00 | **unknown** | that line is the total of the five. It need not be the supply type that sells most |
| 20 | one invoice on both registers under two numbers, with State 29 and 29-Karnataka; one for milk, nil-rated on one and exempt on the other; two of four cash bills, with URP and with nothing for the GSTIN | **unknown** | two programs write one sale in two ways |
| 21 | registers that come to the same and are no sign: 15,000.00 and 15,002.00 to one customer on one day; a shop, a copy of it, and another shop with twice as much; two groceries that each sold 300.00 of nil-rated goods; a shop that was closed, 0.00, and a kiosk that sold for 4.00 | **all added** | 30,002.00; 4,350.00 + 8,700.00 = 13,050.00; 17,500.00 and 600.00 in 3.1(c); 4.00 |
| 22 | two gyms, six members at 1,000.00 and four at 1,500.00 | **unknown**; one register with all ten in place of the two: **12,000.00**, CGST = SGST **1,080.00** | the sales are separate, and the files do not show it. This is what the check costs |
| 23 | two juice counters that sell at 20.00, 50.00 and 80.00 on ten days, one of them each glass twice a day, the other three times | **both added** | (2 + 3) x 150.00 x 10 = **7,500.00**; CGST = SGST **675.00**. Every line is on the other too, but not as often |
| 24 | three students' fees of 6,000.00, 7,500.00 and 9,000.00, billed on the 15th in one register and on the 30th in the other | **both added** | 2 x 22,500.00 = **45,000.00**; CGST = SGST **4,050.00**. No day in common |
| 25 | for a quarter: rents of 10,000.00, 12,000.00 and 15,000.00 on the 1st, a register for each month | **all added** | 3 x 37,000.00 = **1,11,000.00**; CGST = SGST **9,990.00** |
| 25 | beside them books with 37,000.00 on the last day of each month, or with 66,000.00 and 45,000.00 for two buildings on 30 September | **unknown** | what is dated the last day stands for the month, or for the quarter |
| 25 | for a quarter: books with 37,000.00 on 31 July and 20,000.00 on 31 August for two buildings, and a kiosk's four sales of 9,250.00 from July to September | **both added** | 4 x 9,250.00 = 37,000.00 as well, but a line stands for nothing later than itself: 37,000.00 + 20,000.00 + 37,000.00 = **94,000.00**; CGST = SGST **8,460.00** |
| 26 | the counter's bills, and books with nothing but the cash line for them, dated the 29th | **unknown** | a single line stands for the month up to its day. Three sales of 6,900.00 to the 8th, and one of 6,900.00 on the 29th in another shop: **both added**, 13,800.00 |
| 27 | Hosur Road's and Peenya's invoices, two customers each, and sales to people of 500.00 + 1,000.00 in one and 1,500.00 in the other | **both added** | no customer comes to the same on both, so these are two branches: 60,000.00 + 1,40,000.00 + 1,500.00 + 50,000.00 + 12,345.60 + 1,500.00 = **2,65,345.60**; IGST **20,000.00**; CGST = SGST 5,400.00 + 135.00 + 4,500.00 + 1,111.10 + 135.00 = **11,281.10** |
| 27 | one month from two programs with other numbers and dates: 60,000.00 to one firm on both, 40,000.00 to a second, but to a third on the other register, and 1,500.00 to people | **unknown** | half of the customers come to the same on both, and all lines to 1,01,500.00 |
| 28 | the counter's bills, and its books with a wrong last letter in the GSTIN of the invoice of 40,000.00 | **unknown** | a wrong GSTIN is the same as none, but the cash line is still the total of the bills |
| 28 | two shops with one line CASH/09 of 20,000.00 each, and NOTREGISTERED00, fifteen zeros or the same wrong GSTIN for the customer | **unknown** | a filler names nobody, so it does not prove one register. Counted once, 3,600.00 of tax could be missing |
| 29 | the counter's bills, and books with a line for each of three shops and an invoice to a firm, 6,900.00 + 8,200.00 + 5,400.00 + 40,000.00 = 60,500.00; so too with two bills to other firms in the till | **unknown** | the first line is the total of the bills. Counted twice: 60,500.00 + 6,900.00 = 67,400.00 |
| 29 | the same, the first line dated the 23rd or the 26th | **both added** | a line of the 23rd cannot have the bill of the 24th; one of the 26th has neither the date of the last bill nor that of a month's total. **67,400.00**; CGST = SGST **6,066.00** |
| 29 | the books without the first line, and three sales of a shop that come to 5,400.00 like the third line | **both added** | three sales are too few to be a month's total. 53,600.00 + 5,400.00 = **59,000.00**; CGST = SGST **5,310.00** |
| 30 | a till with three bills on each of five days, and books with a line for each day and two other sales to people; or the bills of two tills, and one to a firm that is not in the line of its day | **unknown** | on four days the line is the total of that day's bills, as rule 46 allows one invoice "at the close of each day" for small sales to people. Counted twice: 7,500.00 + 13,340.00 = 20,840.00 |
| 30 | two counters of a museum on the four Saturdays: one with two tickets for 500.00 a day; the other with a group for 1,000.00 on three and for 700.00 on the fourth, or with both on all four | **both added** | three dates are not enough: 3,700.00 + 8 x 500.00 = **7,700.00**. And two sales are no total of two: 4 x 1,700.00 + 8 x 500.00 = **10,800.00**; CGST = SGST **972.00** |
| 31 | eight shops that sold 100.00, 200.00, 400.00 and so on, and books that have five of them, 17,300.00, in two lines, or in one line beside another sale to people; nine shops, and books that have all of them or all but one | **unknown**, naming the shops that the books have, and the books | 100.00 + 400.00 + 800.00 + 3,200.00 + 12,800.00 = 17,300.00 |

What is still counted twice, because no file shows it (the whole list is in the test file, NOT COVERED): books with a line
for each week, rate or kind of payment that hold other sales to people as well; a month from two programs, each with all
its invoices on one day, but not on the same day; one line for only some of more than eight shops; the card sales of a
busy shop, exported again with other numbers; half a month exported again with other numbers and also other dates or no
GSTINs.

For a CA to confirm, beside the figures: that an invoice number beside one customer's GSTIN is one supply, so that it
counts once even if a firm gave it to two supplies (rule 46(b) forbids that; two floors let to one bank, say); and that
nil-rated and exempt supplies may be compared as one, because 3.1(c) has both in one row.

Sources: CGST Rules rule 46(b), 49(b) and 53(1A)(c): the number of an invoice, a bill of supply or a note is "unique for a
financial year" (read 2026-12-31 on https://taxinformation.cbic.gov.in, addresses in the test file).

### Registers that gave too little and said nothing (added 2027-01-01 and accepted by the user that day, awaiting CA sign-off)

Three ways in which Table 3.1 or 4(A)(5) came out too low with nothing on the return to acknowledge: a stray quotation mark (32 to
34, rules in `tests/scenarios/in/test_register_quotes_in.py`), the client's own GSTIN where a customer's belongs (35 to 37, item 4a of
`tests/scenarios/in/test_sales_registers_in.py`), and bills once a week in a longer time than a month (38 to 40, item 4b there). The
tests build the files; tax is 9% + 9% but for 33 and 37. The register of 32, with ditto marks as somebody typed them:

    Customer GSTIN,Customer Name,Document Type,Document Number,Document Date,Place of Supply,Supply Type,Taxable Value,...
    29ZZZCT7007G1ZL,ZZZ Tungabhadra Builders,Invoice,HSR/0101,02-09-2026,29,Taxable,60000.00,...
    29ZZZCT7007G1ZL,",Invoice,HSR/0102,04-09-2026,29,Taxable,400000.00,...
    29ZZZCT7007G1ZL,",Invoice,HSR/0103,11-09-2026,29,Taxable,30000.00,...
    29ZZZCK2020L1ZW,ZZZ Kabini Traders,Invoice,HSR/0104,18-09-2026,29,Taxable,20000.00,...

| | Uploaded | Table 3.1(a) | Why |
|---|---|---|---|
| 32 | this register, by itself or beside Peenya's | **unknown**, naming the register, and its line 3 in the task's summary | from one mark to the next is one customer's name, and HSR/0102 is in it. Before: 60,000.00 + 30,000.00 + 20,000.00 = 1,10,000.00, CGST = SGST 9,900.00, in place of 5,10,000.00 and 45,900.00, so 2 x 36,000.00 = **72,000.00** of tax was missing |
| 32 | this register with four such marks in two lines: for the GSTIN, CGST and SGST on line 3, for the name on line 4 | **unknown**, naming the register and line 3 | the GSTIN's cell goes on to the CGST and has the types in it; the one of the SGST has the line break. Before: the same 1,10,000.00 |
| 33 | the golden purchases sorted by supplier, with a ditto mark for the supplier on SS/26-27/0451 and on MT-7802; the golden GSTR-2B | 4(A)(5) is **unknown**, naming the register; 3.1 as ever | MT-7781 stands between the two. Before: IGST 1,400.00 and CGST = SGST -900.00 in place of 46,400.00 and 8,100.00, so 45,000.00 + 2 x 9,000.00 = **63,000.00** of credit was missing, and the match asked to book two invoices that are booked |
| 34 | both registers as a spreadsheet writes them, a ditto mark as `""""`, and with an address over three lines for a name | 60,000.00 + 4,00,000.00 + 30,000.00 + 20,000.00 = **5,10,000.00**; CGST = SGST **45,900.00**; 4(A)(5) the golden figures | nothing is hidden. As before |
| 35 | two shops with one line CASH/09 of 20,000.00 each and the client's own GSTIN beside it; Peenya's | **unknown**, naming the two | the client is not its own customer. Before: one invoice that is there twice, 92,345.60 + 20,000.00 = 1,12,345.60; if these are two shops, 2 x 1,800.00 = **3,600.00** of tax was missing |
| 36 | two shops with three bills each to people and the client's own GSTIN beside them; both sold for 500.00 on the 5th | **both added**: 3,500.00 + 3,600.00 = **7,100.00**; CGST = SGST **639.00** | before, "one customer, one day, one amount", and so no figure |
| 36 | a till's twelve bills with the client's own GSTIN, 6,900.00, and two to firms, 5,100.00; books with one line for the twelve and two other invoices, 76,900.00 | **unknown** | right is 76,900.00 + 5,100.00 = 82,000.00. Before: 88,900.00, the twelve bills counted twice |
| 37 | an invoice of 40,000.00 to the client's own shop with another GSTIN, in Delhi (IGST 7,200.00) or in the same State (CGST = SGST 3,600.00), on two files; Peenya's | counts **once**: 92,345.60 + 40,000.00 = **1,32,345.60**; IGST **7,200.00** and CGST = SGST **8,311.10**, or none and 8,311.10 + 3,600.00 = **11,911.10** | each registration is a person of its own (CGST Act section 25(4)), so this is an invoice like any other. As before |
| 38 | for July to September: two shops with a bill each Wednesday, the same in both, 10,000.00, 11,000.00 and so on to 23,000.00 | **unknown**, naming the two | fourteen different days, but no more than there are Wednesdays. Before: one register that is there twice, 14 x 16,500.00 = 2,31,000.00; if these are two shops, 2 x 20,790.00 = **41,580.00** of tax was missing. So too for April to June: thirteen Wednesdays, 13 x 16,000.00 = 2,08,000.00 |
| 39 | the same with one bill more on a Thursday, 24,000.00 in July or 23,000.00 in April | counts **once**: **2,55,000.00** and **22,950.00**; **2,31,000.00** and **20,790.00** | fifteen days in 92, or fourteen in 91, are more than there are of any weekday |
| 39 | for July to September: a file for July with six bills on six days, 10,000.00 to 15,000.00, uploaded twice, and one for August with 10,000.00 | July counts **once**: 75,000.00 + 10,000.00 = **85,000.00**; CGST = SGST **7,650.00** | six are enough for days that are all in one month |
| 40 | for September alone: one file with the Wednesdays of 38, uploaded for each of the two shops | **unknown**, naming the two uploads | the file is a bill a week from July on. Before: one file, 19,000.00 + 20,000.00 + 21,000.00 + 22,000.00 + 23,000.00 = 1,05,000.00; if it is of two shops, 2 x 9,450.00 = **18,900.00** of tax was missing. With the Thursday of 39 in it, it counts once: **1,05,000.00** |

What it costs. 32 and 33: a register with such marks has no figure until they are taken out. 35: the same register twice, with no other
GSTIN in it and sales on fewer than six days, had a figure and has none until one of the two is withdrawn. 38 and 40: so does a
register of a quarter that is there twice, if its sales are on 6 to 14 days.

### More than 200 registers (added 2027-01-01, changed 2027-01-02, awaiting CA sign-off)

Accepted by the user on 2027-01-02, in the words they were shown: "The limit is 200 sales registers for a period in place of 60 (two shops with
one file a day have 62 in a month of 31 days)." The day before they had accepted 60. Rules: item 13 of
`tests/scenarios/in/test_sales_registers_in.py`. Each register has one line of 30 September, a shop's cash sales: 10.00 for each unit of its
number, so 4,010.00 for shop 401. Tax is 9% + 9%. No shop's sales are those of two others together, as the smallest two come to 8,030.00.

| | Uploaded | Table 3.1(a) | Why |
|---|---|---|---|
| 50 | 200 shops with a register each for September, 401 to 600, and the golden purchases | 10 x 200 x (401 + 600) / 2 = **10,01,000.00**; CGST = SGST **90,090.00** | 200 are put together as ever |
| 50 | beside them an older register for 401, with 4,000.00 | **unknown**, and no register named; 4(A)(5) golden | 201 are too many, and none is compared. Withdrawn, the table is as in the line before |
| 50 | the 200 and one of July, for July to September | **unknown** | the 201st with a line in the period of this return. September's return has its figures |
| 50 | one file with 600 and with the sale of a shop 601 to a firm, in place of the file for 600 | 10,01,000.00 + 6,010.00 = **10,07,010.00**; CGST = SGST **90,630.90** | 200 again. So too with a copy of that file, which has a customer's GSTIN, and with a register of October |
| 50 | with a copy of the file for 401 as well | **unknown** | one cash line does not prove one register, so the copy is the 201st |

Firms that had no figure with a limit of 60 and have theirs now: 21 branches with a register for each month, 63 in a quarter; two shops with a
register for each day, 62 in a month of 31 days.

### What a return was made from (added 2027-01-01, awaiting CA sign-off)

Accepted by the user on 2027-01-01, in the words they were shown: "Each return lists the registers it was made from", and what was left
out. Rules: `tests/scenarios/in/test_made_from_in.py`. The list (`made_from`) changes no figure. Of September each of these files has:

| File | Documents | Lines | First and last date | They come to | Of other months |
|---|---|---|---|---|---|
| Hosur Road | 4 | 5 | 2 and 30 September | 60,000.00 + 1,00,000.00 + 40,000.00 + 75,000.00 + 20,000.00 = **2,95,000.00** | 1 line, 10,000.00 |
| Peenya | 6 | 6 | 2 and 30 September | 50,000.00 + 12,345.60 + 30,000.00 + 8,000.00 + 1,500.00 + 2,250.00 = **1,04,095.60** | 1 line, 7,000.00 |
| the month of both | 10 | 11 | 2 and 30 September | 2,95,000.00 + 1,04,095.60 = **3,99,095.60** | 2 lines, 17,000.00 |
| the golden purchases, credit | 7 | 7 | 5 and 28 September | 18,000.00 + 45,000.00 + 2,222.21 + 1,400.00 - 1,800.00 + 10,800.00 + 7,200.00 = **82,822.21** | none |

Held are KP/0915, MT-7802 and HF-2026-118: 2,222.21 + 10,800.00 + 7,200.00 = **20,222.21**. Not booked is VL/889: 720.00 + 720.00 = **1,440.00**.

| | Uploaded | The list | To check it by |
|---|---|---|---|
| 51 | Hosur Road; Peenya's register of August by mistake, then the one of September; Hosur Road's once more, byte for byte. The golden purchases twice. GSTR-2B of September, of August, and of the client's registration in Delhi | two sales registers, one purchase register, one GSTR-2B, 3 documents held, 1 not booked. Left out: 2 to 30 August, a copy; a copy; August, another GSTIN | 2,95,000.00 + 1,04,095.60 = 3,99,095.60 = 3,12,345.60 + 75,000.00 + 9,500.00 + 2,250.00 in Table 3.1. 82,822.21 - 20,222.21 = 62,600.00 = 46,400.00 + 8,100.00 + 8,100.00 in Table 4(A)(5) |
| 52 | Hosur Road, the month of both, Peenya, Hosur Road saved by another program. The golden purchases, lines 2-4 (with VL/889 in August), all, and lines 5-8. GSTR-2B has VL/890 too, without credit | four and three registers. Counted on an earlier one: of the month 4 documents, 2,95,000.00; of Peenya's all 6; of the last all 4. Of the purchases 3 documents, 65,222.21, and then all 4, 17,600.00. None is not booked | 2,95,000.00 + 3,99,095.60 + 1,04,095.60 + 2,95,000.00 - (2,95,000.00 + 1,04,095.60 + 2,95,000.00) = 3,99,095.60. 65,222.21 + 82,822.21 + 17,600.00 - (65,222.21 + 17,600.00) = 82,822.21 |
| 53 | no register of September, but Peenya's of August twice and one without a line; then one cash line of 20,000.00 in the same file for two shops, and no GSTR-2B; then Hosur Road with a credit note of 5,000.00 under the number of its invoice HSR/0101, beside a register that cannot be read, and purchases without SS/CN/0032 | the files all the same, each with what it has: 1 document of 20,000.00 twice; 5 documents in 6 lines, 2,90,000.00; 6 documents, 82,822.21 + 1,800.00 = 84,622.21. Held and not booked: null | there is no figure to check |
| 54 | a register for September from each of 61 shops; registers of twelve other months, GSTR-2B files of eleven | all 61; of the others the ten uploaded last, and "2 more", "1 more" | a client uploads some files every month |

## Files that do not fit (added 2026-12-31, awaiting CA sign-off)

The user decided on 2026-12-31 what a draft does with files of the client that it cannot use: "Read the register anyway if all
its columns are there, in any order. For any other file Lodgr can't read, show a red flag on the return that the approver
must acknowledge." The examples are built in the tests from the documents above.

**Registers with their columns in another order** (rules: `tests/m2_support.py` item 4; cases:
`tests/scenarios/in/test_register_columns_in.py`). The header of Peenya's register, as the layout has it and moved:

    Customer GSTIN,Customer Name,Document Type,Document Number,Document Date,Place of Supply,Supply Type,...
    Document Type,Document Number,Customer GSTIN,Customer Name,Document Date,Place of Supply,Supply Type,...

| | Uploaded | Draft | Why |
|---|---|---|---|
| 1 | the golden sales and purchase registers with their columns moved, also with a header in small letters, and the GSTR-2B | `expected/gstr3b_draft.json` exactly, the same lines cited | all columns are there |
| 2 | Hosur Road as ever, Peenya with the header above | 3.1(a) taxable 2,20,000.00 + 92,345.60 = **3,12,345.60**, IGST **20,000.00**, CGST = SGST 7,200.00 + 8,311.10 = **15,511.10** | as example 1 of the section before. Before this rule: 2,20,000.00 and 7,200.00, with 2 x 8,311.10 = 16,622.20 of tax missing and nothing said |
| 3 | the purchases in two files, lines 2-4 as ever and 5-8 with their columns moved | 4(A)(5) **46,400.00 / 8,100.00 / 8,100.00 / 0.00**, as with one file | the two are the golden register |
| 4 | a register with a column more ("Cancelled", or an empty one), one missing, or one twice | not read as a register | what its lines mean would be a guess; Intake says which columns these are (ISS-0141) |

**Any other file Lodgr cannot read** (rules and cases: `tests/scenarios/test_documents_not_read.py`). It puts one red
flag, `document_not_read`, on the first figure of every return of the client, 3.1(a) taxable value. The flag names the file,
and the approver has to acknowledge it. No figure changes because of it.

| | Uploaded | Draft | Why |
|---|---|---|---|
| 5 | the golden documents and a letter | `expected/gstr3b_draft.json` in every amount, and the flag. Without the letter, drafted again: no flag, the same version as before the letter came | nobody but a person can tell that the letter does not matter |
| 6 | the purchases in two files: lines 2, 3, 4, 6; and lines 5, 7, 8 with a column "Cancelled" | 4(A)(5) IGST **45,000.00**, CGST = SGST **8,100.00**, and the flag. The second file has YD/26/3344 with 1,400.00, so the right IGST is 46,400.00 | the figure is as low as before this rule, but the return now says that a file is not in it |
| 7 | the two files of 6 as they should be, the second not looked at by Intake yet | as 6; drafted again after Intake: **46,400.00**, no flag | the same is true of a file nobody has looked at |
| 8 | the letter twice; one of the two withdrawn | the flag names both; then the one that is left | each upload is withdrawn by itself |
| 9 | the sales register, stored as unknown by an older Lodgr; then the same file uploaded again | no figure in Table 3.1, and the flag; then the golden draft, no flag | the same bytes are now read, so nothing is missing |
| 10 | the golden documents, with letters for zeros in the taxable value of MT-7781, on the purchase register (`25OOOO.OO`) or in the GSTR-2B (`"25OOOO"`) | 4(A)(5) has **no figure** and that file is named, as before; Table 3.1 as ever, with the flag on its first figure. The four amounts entered by hand: nothing is missing any more, and the flag is still there | Lodgr knows what the file is, but could not read it. Once amounts are entered, only the flag says so |

**An old purchase register beside the corrected one** (rules: `tests/scenarios/in/test_itc_match_in.py`, "Several purchase registers"; more
examples: `../in-reco-2026q2/README.md` section 4). The user decided on 2026-12-31 that purchase registers follow the rule for
sales registers: "if two registers differ, the figure stays empty until the wrong one is withdrawn, whatever the upload order."

| | Uploaded | Draft | Why |
|---|---|---|---|
| 11 | the golden purchase register ("old"), and the same without YD/26/3344, IGST 1,400.00 ("corrected"), in either order; with the golden sales register and GSTR-2B | 4(A)(5) has **no figure**, both registers named; Table 3.1 as ever. The old one withdrawn: IGST 46,400.00 - 1,400.00 = **45,000.00**. The corrected one withdrawn: **46,400.00** | the files do not say whether YD/26/3344 was taken out or booked later. Before this rule, the old one uploaded last gave 46,400.00 and nothing was missing |

**An invoice reported a month late** (rules and cases: `tests/scenarios/in/test_late_invoice_in.py`). The user decided on 2026-12-31: "asking
a CA before changing any figure. Until then: the September return names the invoice and the missing credit; the August advice
is corrected." The amounts are what Lodgr gives today, not a ruling.

SS/26-27/0451 of ZZZ Steel Traders (taxable 1,00,000.00, CGST 9,000.00, SGST 9,000.00) is dated 28 August here, in the books and in
GSTR-2B, in place of 5 September. The supplier reported it in September, so it is in September's GSTR-2B. August's GSTR-2B has one
other invoice only, MT-7000 (100.00, IGST 18.00).

| | Month | Draft | What it says now |
|---|---|---|---|
| 12 | September | 4(A)(5) IGST 46,400.00; CGST = SGST 8,100.00 - 9,000.00 = **-900.00**, which is the credit note SS/CN/0032 alone. As before | a note, no red flag: SS/26-27/0451, booked in 2026-08, credit 9,000.00 + 9,000.00 = **18,000.00**, is not in the figure |
| 13 | August | 4(A)(5) **0.00**, and the invoice on hold with 18,000.00. As before | the advice: if the supplier reports it in a later month, Lodgr takes the credit by itself in neither. Before: "it stays out of eligible ITC until it appears in GSTR-2B and agrees with the register", but then it was in September's GSTR-2B and stayed out all the same |
| 14 | September | as before in each case | the same note for an invoice booked in October; for one with another date in GSTR-2B; for a number in small letters; for a debit note. Two invoices, SS/26-27/0451 and MT-7781 (IGST 45,000.00) of 29 August, are each named, together 18,000.00 + 45,000.00 = **63,000.00** |
| 15 | September | as before | no note, but advice in the match: booked in August at 90,000.00, that the amounts differ; not booked at all, that booking it in August does not bring the credit into September |

**An invoice booked a month after it was reported, and a wrong date in the books** (50 to 59, added 2027-01-01; rules 7 to 12 and cases in the
same file). The user decided on 2027-01-01 (ISS-0149) that the return of the month in which the invoice is booked names it and the missing
credit. No figure changes: in which month the credit is taken is open (judgement 5).

The invoice of 12 to 15, of 28 August, is in August's GSTR-2B here, after MT-7000, and not in September's. Amounts of 4(A)(5) are IGST / CGST /
SGST / cess.

| | The books have it | Draft | What it says now |
|---|---|---|---|
| 50 | with September's register, under 3 September, the day of booking; in August only MT-7000 | August, drafted and exported before: 18.00 / 0.00 / 0.00 / 0.00. September: 46,400.00 / **-900.00 / -900.00** / 0.00. August, drafted again: as before | September, a note: SS/26-27/0451, reported in 2026-08, credit 9,000.00 + 9,000.00 = **18,000.00**, is not in the figure. Before: nothing, and the advice to ask the supplier for what August's GSTR-2B has. August, drafted again, has the note of 12 for the same credit, and both say that it is claimed once |
| 51 | under 28 August; or under both dates; or under 28 August, and September's GSTR-2B has it a second time | August 0.00 / **9,000.00 / 9,000.00** / 0.00 (MT-7000 is not in these books), September as in 50 | neither names it, as August's figure has the credit. Before: in the third case September named 18,000.00 as missing, in the second it said to ask the supplier. So too for two rows in September, whose own GSTR-2B has it |
| 52 | as in 50, but: in August, and September's GSTR-2B has it (13); in September, and the GSTR-2Bs of June and October; twice in September; as a debit note; in small letters; and with two GSTR-2Bs for August, of which one has it | as before in each case | the note in the month of the books, with the credit of 18,000.00 once. With MT-7781 (IGST 45,000.00) booked under 29 August and in September's GSTR-2B, September has both notes: 18,000.00 reported in August, 45,000.00 booked in August |
| 53 | under 3 September, and August's GSTR-2B has it with `itcavl` "N", without tax, under reverse charge, or at 1,00,000.00 for 90,000.00 in the books | September as in 50 | no note; the advice names August and says which of these it is. The credit note SS/CN/0032 in August's GSTR-2B and September's books: September 46,400.00 / 9,000.00 / 9,000.00 / 0.00, August **no figure** (ISS-0104), and September's advice names August |
| 54 | under 3 September, and no GSTR-2B has it | September as in 50 | the advice to ask the supplier to report it. If Lodgr has no GSTR-2B for August, or one with letters for zeros (`"1OO"`): to look for it there first |
| 55 | under 3 April, and March's GSTR-2B has it of 28 March | not drafted | by the rule on financial years it is another document, so no note. April's advice names March and says to compare the date |
| 56 | the golden GSTR-2B, with the invoice of 5 September; under 5 August, a typing mistake | 46,400.00 / -900.00 / -900.00 / 0.00. With the right date: **46,400.00 / 8,100.00 / 8,100.00 / 0.00** | the note of 12 says first to compare the date, and how a wrong one is put right. Before: to ask a CA and to enter the credit by hand |
| 57 | as in 50, and then with the right date, 28 August | August 18.00 / **9,000.00 / 9,000.00** / 0.00, September as in 50 | both notes of 50 say it too. With the right date there is none |
| 58 | under 3 September at 1,00,001.00; or as in 12; or under 3 September, and August's GSTR-2B has it of 28 July | as before | of the first the advice in the match says it of date and amounts. Of the other two nothing says it: the right date would bring the credit into no month |
| 59 | under 28 March and under 3 April, and April's GSTR-2B has it of 28 March | not drafted | April's match takes the row of 3 April, as a month's match does not look at the financial year, and has the credit of **18,000.00**. So March's match does not name it. Its advice says that April has it and that it is booked more than once |

**The red flag for files that contradict each other** (rules and cases: `tests/scenarios/in/test_documents_that_do_not_fit_in.py`). Where
registers do not fit together, or two different GSTR-2Bs are there for one month, the table has no figure. The first figure of
that table then has the flag `documents_do_not_fit`, which names the files and is still there when the amounts are entered by hand.

| | Uploaded | Draft | Why |
|---|---|---|---|
| 16 | the golden sales register, and the same with 2,04,000.00 (CGST = SGST 18,360.00) for 2,40,000.00 on NHS/26-27/0301; the golden purchase register in two parts, lines 2-4 and 5-8, and the first part twice more, with 25,000.00 (IGST 4,500.00) and with 2,60,000.00 (IGST 46,800.00) for 2,50,000.00 on MT-7781; the golden GSTR-2B | **no figure** in either table, as before. A flag on 3.1(a) taxable value names the two sales registers, one on 4(A)(5) IGST the three first parts of the purchases | the second part fits with each of the first ones, so it is not named |
| 17 | then all 24 amounts are entered by hand | nothing is missing any more, but **both flags are still there**, and they are in what the approver acknowledges and in the exported file. The amounts cleared, the wrong files withdrawn, drafted again: `expected/gstr3b_draft.json`, no flag | before this rule each amount only said that it was entered by hand: 24 flags, and none of them that the registers contradict each other |
| 18 | the two sales registers of 16, a letter, and the first part of the purchases with `25OOOO.OO` (letters for zeros) | 3.1(a) taxable value has two flags: two sales registers do not fit, and two files could not be read. 4(A)(5) has no figure and no flag | the register that cannot be read contradicts nothing, and it is named in the flag for such files |
| 19 | the golden GSTR-2B, and the one from before SS/26-27/0451 was filed | 4(A)(5) has **no figure**, as before, and the flag on its IGST names the two. The older one withdrawn: 62,600.00 in all; the other one withdrawn: 62,600.00 - 18,000.00 = 44,600.00 | the portal makes one GSTR-2B for a month, so one of the two is not it |
| 20 | the golden documents, and once more the sales register without NHS/26-27/0304 (line 6) and lines 2-3 of the purchases beside lines 2-4 and 5-8; then, in place of the two that lack a line, Peenya's sales register with the sale of NHS/26-27/0304 (Bhadra Interiors, 15 September, 15,432.10, CGST = SGST 1,388.89) in it as PNY/0103 | first **no figure** in either table, and both have the flag, each for its two files; then none in Table 3.1, with the flag, and 4(A)(5) **46,400.00 / 8,100.00 / 8,100.00 / 0.00** without one | the flag says that the files do not fit, whatever the reason: here a register lacks a document of the other, and there one sale may stand under two numbers |

**The red flag for a register that was cut short** (rules and cases: `tests/scenarios/in/test_register_totals_in.py`). The user decided on
2027-01-01 that a line is flagged if its Total is not the sum of its amounts. A file that breaks off inside the last cell of a line can still
be read, and Lodgr sums what is left. The first figure of the table then has the flag `total_is_not_the_sum`, which cites the lines. No
figure changes because of it.

| | Uploaded | Draft | Why |
|---|---|---|---|
| 21 | the golden sales register, broken off in line 3 after `2188` of the Total 2,18,890.59 | 3.1(a) taxable 2,40,000.00 + 1,85,500.50 = **4,25,500.50**, IGST **33,390.09**, CGST = SGST **21,600.00**, all other rows 0.00, as before; now with the flag, for line 3 | the lines after it are gone. In place of 4,89,237.68 / 33,390.09 / 27,336.35 / 27,336.35 that is 2 x 5,736.35 = 11,472.70 of tax too little |
| 22 | the golden purchase register with the credit note SS/CN/0032 in line 4, broken off in line 5 (KP/0915) after `14567.8` of the Total 14,567.81; the golden GSTR-2B | 4(A)(5) IGST **45,000.00**, CGST = SGST **8,100.00**, as before; now with the flag, for line 5 | YD/26/3344 with IGST 1,400.00 stood below. A paisa is missing from the Total, but every other amount in the file has two decimals |
| 23 | the amounts of 21 and 22 changed by hand; then cleared, the whole files uploaded, the two others withdrawn, drafted again | the flags stay, beside `differs_from_computation`; then `expected/gstr3b_draft.json`, no flag | what a draft found stays true of it |
| 24 | registers with one Total or another changed | flagged: 70,801.01 for 70,800.00; `11800`, `11800.` or nothing in the last line, where all else has two decimals; `as agreed`; -70,800.00 on an invoice. Not flagged: 70,801.00 for 70,800.00; 1,60,000.00 on both lines of HSR/0102 (1,18,000.00 + 42,000.00), also when another supplier has an invoice with the same number; no Total at all; a file that a spreadsheet wrote (`218890.59`, `283200`) | one rupee is what rounding does, and the invoice's total is what many programs repeat. How a Total is written says something only in the last line, because a cut shows only there |

**Files that came after the draft** (rules and cases: `tests/scenarios/test_documents_after_the_draft.py`). The user decided on 2027-01-01 that the
return lists them. The list, `later_documents`, stands beside the version: it changes no figure, it is not a flag, and it stops nothing.

| | Uploaded | Return | Why |
|---|---|---|---|
| 25 | Hosur Road's register, the golden purchase register and GSTR-2B; drafted; a day later Peenya's register | 3.1(a) stays **2,20,000.00 / 20,000.00 / 7,200.00 / 7,200.00** in review, approved and exported, as before, and now lists one sales register that came later. Reopened and drafted again: **3,12,345.60 / 20,000.00 / 15,511.10 / 15,511.10**, nothing listed | example 1 of "Several sales registers for one month": without Peenya 2 x 8,311.10 = 16,622.20 of tax is missing, and nothing said so |
| 26 | after the golden draft: the same sales register again, Peenya's, purchases of September, the GSTR-2B from before SS/26-27/0451 was filed, a purchase register with letters for zeros, a letter; and registers of October and August only, August's GSTR-2B, a bank statement, a Tally export | the first six are listed, the last five are not. A register with one line of August and one of October is not listed either, but it is when it breaks off inside its last Total (`23600.0`) | a new draft would read or flag the first six. The others have nothing of September. What the one that breaks off has lost may have been of September, and a new draft flags it |
| 27 | Peenya's register between the request of a draft and its run; the second part of the purchases (YD/26/3344, IGST 1,400.00) while the draft reads its first file | Peenya's sales are in the figure and not listed. IGST is 45,000.00 and the second part listed, or 46,400.00 and it is not | a file is in the draft or on the list, never in neither and never in both |

**The red flag for a table without a figure** (rules and cases: `tests/scenarios/test_drafted_without_figure.py`). The user decided on 2027-01-01
that other empty tables that are filled in by hand have a flag as well. `drafted_without_figure` stands on the first figure of the
table, says why Lodgr had none, and is still there when the amounts are entered.

| | Uploaded | Draft | Why |
|---|---|---|---|
| 28 | the golden sales register and GSTR-2B, and the purchase register without the credit note SS/CN/0032 (line 6; CGST = SGST 900.00) | 4(A)(5) has **no figure**, as before; its IGST has the flag, for that credit note's line in the GSTR-2B. Entered by hand: 46,400.00 / 9,000.00 / 9,000.00 / 0.00, together 64,400.00, and **the flag is still there** in the approval and the export. Cleared, the golden register uploaded, the other one withdrawn, drafted again: **46,400.00 / 8,100.00 / 8,100.00 / 0.00**, together 62,600.00, no flag | what the invoices come to is 1,800.00 too much. Before this rule the approver saw four amounts entered by hand, and nothing of the credit note |
| 29 | files that come and go | the flag says: no sales register; no purchase register; no GSTR-2B; two of these; a document that awaits a ruling, for its line; a credit note that the books have with other amounts (9,000.00 for 10,000.00), for both lines; no GSTIN on record; no rule in effect (March 2026). It is not on a table that is empty for files that do not fit together or cannot be read | these have flags of their own |

## Purchases in several lines (ISS-0137, added 2027-01-01, awaiting CA sign-off)

The September purchases of `in-reco-2026q2`, some of them with a line for each tax rate (its README, section 7a, has the lines), with the
golden sales register and GSTR-2B. Rules, accepted by the user on 2027-01-01, and cases: `tests/scenarios/in/test_document_in_several_lines_in.py`. They
raise Table 4(A)(5) where the lines of a purchase come to exactly what GSTR-2B has for it. Amounts of 4(A)(5) are IGST / CGST / SGST / cess.

| | Uploaded | Draft | Why |
|---|---|---|---|
| 30 | MT-7781 in three lines: 55,000.00 (IGST 2,750.00), 1,62,500.00 (29,250.00) and 32,500.00 (13,000.00) | `expected/gstr3b_draft.json`: 46,400.00 / 8,100.00 / 8,100.00 / 0.00, all three lines cited, no flag and no note | 2,750.00 + 29,250.00 + 13,000.00 = 45,000.00, as in GSTR-2B. Before the rules IGST was **1,400.00**: 45,000.00 of credit missing, and the return did not say so |
| 31 | every purchase and the credit note in three lines (`purchase_register_2026-09_by_rate.csv`) | the same | before the rules there was no figure, for want of the credit note. With the credit note alone in one line it was 0.00 / -900.00 / -900.00 / 0.00: 64,400.00 of credit missing, and nothing said |
| 32 | SS/26-27/0451 in three lines, the third (13,000.00, CGST = SGST 2,600.00) dated 28 August | 46,400.00 / **-900.00 / -900.00** / 0.00, as before | only lines of September are compared: 550.00 + 5,850.00 = 6,400.00 each, 12,800.00 against 18,000.00. The match has one amount_mismatch of 5,200.00, which names August |
| 33 | SS/26-27/0451 in no line of September. One register has it in three lines of 28 August, as in GSTR-2B, and twice more in one line of 3 October; another has the three lines of 28 August twice | 46,400.00 / **-900.00 / -900.00** / 0.00, with the note of example 12: one invoice, 18,000.00, August and October, every line cited | in which month the credit is taken is for a CA, as in example 12 |
| 34 | its three lines of 28 August once, with SGST 2,599.99 in the third, or with the third on another register | 46,400.00 / **-900.00 / -900.00** / 0.00, without the note | no register has what GSTR-2B has. The match says that it is booked in August with other amounts |

## Judgements a CA must confirm

1. 4(A)(5) claims only ITC on which the books and GSTR-2B agree exactly; the portal would
   auto-populate all of GSTR-2B (77,224.21). The preparer may decide otherwise; Lodgr flags it.
2. The B2C summary row (line 4) is one register line for many walk-in sales; 3.1(a) includes it.
3. The SEZ supply under LUT goes in 3.1(b) with taxable value only.
4. Several sales registers: one number on two of them with different contents is taken for a mistake in one of them,
   because the shops of one GSTIN must not give a number twice in a financial year.
5. **Open, not ruled here:** in which month 4(A)(5) takes the credit of an invoice that is booked after GSTR-2B has it (50 to 57), or is in the books of August and in
   September's GSTR-2B (examples 12 to 15). Until a practising CA has answered, neither draft has it and September's names it.
6. A purchase that the books have in several lines gives its credit if the lines come to what GSTR-2B has for it, to the paisa (examples 30 to 34).
