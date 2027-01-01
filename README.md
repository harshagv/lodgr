# Lodgr

**Agents prepare. You sign.** Self-hosted agents for Chartered Accountant firms in India and CPA
practices in Australia: document intake, reconciliations, return drafts and statutory calendars, for a
qualified human to review. No return is exported before one has approved it.

> **Status: M3 in progress.** Health Check and Compliance Watchdog (M1), Intake and Reconcile (M2)
> and Returns Prep drafts with lineage, bearer-token users and four-eyes sign-off (M3) are built
> and tested against synthetic data only; `GET /api/agents` says what each agent does of its job today.
> Notice Desk, Audit Assist and Practice Desk still reply `not_implemented`. Several tax treatments
> await a practising CA's or CPA's ruling (`issues/open/`), and no rule in `packs/` has been verified by
> a human yet. Nothing is filed or sent, and production mode is still refused. Lodgr prepares work for a
> qualified professional; it is not tax or legal advice.

## Run it

```bash
make dev            # demo: API on 127.0.0.1:8000 (/api/docs), simulators on :8100, one worker
make test           # unit + acceptance tests, offline
make gate BASE=main # the deterministic merge gate
make env && make up # Docker + PostgreSQL (demo data)
```

Needs Python 3.12. `make dev` needs no accounts, keys or Docker: it uses SQLite under `var/`,
seeds a demo firm (`demo-firm`) with six synthetic clients, and points every connector at the local
simulators. No route or command adds another firm or client yet.

**Upgrading.** Stop Lodgr, and every worker you started yourself, before you start the new version (`make down`,
or Ctrl-C where `make dev` runs): a worker that still runs the old version goes on computing the old way, and one
from December 2026 or earlier could even store its figures over newer ones, without a flag. If the log says
"cannot set up the tables while others use them", something still has the database open: an old Lodgr, a `psql`
session, a backup. Lodgr goes on by itself once that is closed, and you can stop it while it waits.

**Users and API tokens.** The first partner of a firm is created only from the command line, which
prints their API token once:

```bash
python -m app bootstrap-partner --tenant <firm id> --name "<name>" \
  --membership-body ICAI|CPA|TPB --membership-number <n>
```

Send it as `Authorization: Bearer <token>`. Partners then add users (`POST /api/users`); tokens are
issued with `POST /api/users/{id}/tokens` (shown once, stored only as a SHA-256 hash) and revoked
with `DELETE /api/tokens/{id}`. The last partner of a firm stays one (`409`) until somebody else has
been made a partner, because the command line creates only the first one, never another, not even for
a firm that has none left. In the list of the firm's users (`GET /api/users`) partners and
managers see each user's whole record, membership number included; preparers, articles and viewers
see each user's id, name and role only, and client users may not see the list. `GET /api/me` shows
every user their own whole record. Demo and test modes still accept the M0 `X-Lodgr-Tenant` header
on the pre-M3 endpoints when no `Authorization` header is sent.

**One membership, one user.** In a firm, a membership belongs to one user: the professional body and the
number, however the number is written. Capitals, spaces, punctuation and accents make no difference, nor do the
digits of another script: 99-0001 and ९९०००१ are 990001. A second user who is given it gets `409`, which names
the user who has it, and nobody can approve a return that was prepared under their own membership. Until
January 2027 the digits of another script made another number. If two users of a firm have one membership from
that time, both keep their access, but neither can approve what the other prepared, and the log names the two
at every start ("holds the same membership"). A partner then gives one of them their own number
(`PATCH /api/users/{id}`) or, if both are one person, revokes the tokens of one. An export looks again at who
approved the return: if they share a membership with somebody who prepared it, held now or earlier, it gets `409`
until the return has been reopened and somebody else has approved it. What was exported before stays.

**Capacity.** The API serves at most `LODGR_API_MAX_REQUESTS` (20) requests at once, at most
`LODGR_API_MAX_REQUESTS_PER_USER` (8) of them one user's. A user's request beyond their share gets
`429` with `Retry-After`, and nothing is done; beyond the total, a request waits up to
`LODGR_API_ADMISSION_WAIT_SECONDS` (5) for a turn, then gets `503` with `Retry-After`, as does a
request that finds no database connection within `LODGR_DB_POOL_TIMEOUT_SECONDS` (10). The total
must not exceed `LODGR_DB_POOL_SIZE` (20) and must stay below `LODGR_API_THREADS` (40); startup and
`make check-config` refuse anything else. A request takes its turn only once its body has arrived; a
body not received within `LODGR_API_BODY_TIMEOUT_SECONDS` (10) gets `408` with `Retry-After` and
`Connection: close`, and nothing is done (a document upload is timed per part instead: it is refused
only if no part arrives for that long, so a large document on a slow link is not cut). Callers not
yet identified as a user (a token this API process has not yet seen succeed, the `X-Lodgr-Tenant`
header, no credentials) together hold at most `LODGR_API_MAX_UNIDENTIFIED_REQUESTS` (half the total)
of the turns, at least 1 and fewer than the total, so a known user's request always finds a turn;
beyond that they wait for a turn and then get `503` like any other. After a restart every token is
unidentified until its first request succeeds. Clients should send a refused request again after
`Retry-After` seconds. Counts are per API process.

**Request size.** A request body may have at most `LODGR_API_MAX_BODY_BYTES` (1048576, 1 MiB) bytes,
on every route but the document upload, which keeps its own cap (a 25 MB document plus 64 KiB of
multipart, `413` as before). A larger body gets `413` with `Connection: close` and nothing is done: a
declared `Content-Length` over the limit is refused without reading the body, a chunked body as soon
as it passes the limit, so the API never holds much more than the limit; do not send it again
unchanged. Startup and `make check-config` refuse a value that is not a whole number above 0. A
reverse proxy in front must allow at least this limit and the upload's 25 MB + 64 KiB (for nginx,
`client_max_body_size 26m`; its default, 1m, would refuse large documents before Lodgr sees them).

**What a body cannot hold.** A NUL character, half of a character (an emoji cut in two), a number that JSON does
not have (`NaN`, `Infinity`, `1e999`), lists and objects nested more than 100 deep, or more than any route accepts:
an object with more than 100 keys, a key whose name has more than 100 characters, more than 2,500 keys or 100,000
items of lists in all. On every route the answer is `422`, whatever the database, and nothing is done. It names the
first field where that is so and does not repeat what was refused; of a name that is too long it gives the beginning.
Any other error in the form of a body has `type`, `loc` and `msg`; since December 2026 no longer `input` and `ctx`.
What a route checks after that, such as the type of a task or the name of a figure, it answers in its own words,
and those can name what was sent.

**How many errors an answer names.** The first 100. If there are more, the last entry of the list has the type
`more_errors` and says how many. Of a list in a client's profile only the first wrong item is looked for, and the
last entry then says that there may be more.

**Logs.** PAN, Aadhaar, TFN and bank account numbers and API tokens are masked in all that the API server
and the worker write: the line of each request, errors and warnings, also in lower case, with other spaces or
dashes, or percent-encoded. An error is logged in its own words, and names in them are not masked, so treat
the log as client data. PostgreSQL writes a log of its own, which Lodgr does not mask.

A bank account number is recognised only directly after a word that calls it one: account, a/c, acct, BSB, acc
or ac, with or without "no" or "number" ("A/c No. 123...", "bank_account=123..."). It is masked from 6 digits,
or from 8 where the word may mean something else ("paid on account, 12000000"). A whole amount that long is
masked there too. Dates, amounts with commas or two decimals, ids and GSTINs stay readable, and so does an ABN, except
directly after such a word. An ACN stays readable directly after "ACN" if its check digit is right.

An amount with commas or a date behind a number is no part of it: in "account 12345678 1,200.50" only the number is
masked, and in "account 4010 12,000.50" nothing is, as a ledger code has fewer digits. So an account number of six to
eight digits in two groups also stays readable when an amount follows directly behind a comma ("account 1234
567,200.50"), and one whose own groups look like a date may ("account 5521 02-07-46").

The account number behind a BSB, 5 to 10 digits, is masked too when a comma, "/", ";", ":", "|", a tab or a line
break stands between the two ("BSB/Account: 062-000/12345678"), and so is a whole amount there; it stays readable
when the BSB is in brackets or no word stands before it. Where more than ten digits stand there in groups, only the
first group counts: with 5 to 10 digits it is masked, and a balance behind it stays readable ("12345678 1200"); with
fewer, all of them stay readable ("1234 5678 1200"). Those of an amount with commas or of a date do not count: in
"1234 5678 250,000" the first eight are masked.

"_" between the groups of an Aadhaar number or a TFN counts only directly after its name, or signs and "no" or
"number" after that. The names are Aadhaar, Aadhar, UID, TFN, Aadhaar card and tax file number, also written as
tax_file_number or TaxFileNumber: TFN_876_543_202.pdf, "TFN (876_543_202)" and tax_file_number_876_543_202.pdf are
masked, ZZZ_876_543_202.pdf and tax_file_876_543_202.pdf are not. A bank number with "_" between its groups is not
recognised as one.

What stands beside a number does not keep it from being masked, also with only a space between. A date, a time
or an amount beside it stays readable. Where digits in a row could be two numbers that overlap, all of both is
hidden but the last three or four digits, so a year or a figure beside a number may be hidden with it. One case
stays readable: a TFN behind two digits (10 to 99) that pass for an ABN with it, about one in 89 of those ("15 876
543 742").

The same rule holds for the texts Lodgr stores (summaries, errors, notes, reasons, file names) and for the
audit log, where the name of a fact in a client's profile counts as the word before its value. The profile
itself stays as it was entered.

**The audit log.** Lodgr records what agents and people do with tasks, documents, client profiles, returns, users
and tokens: who, when and what. Entries are only ever added, and each is linked to the one before it by a hash.
`GET /api/audit/verify` tells partners and managers whether the links are sound and how many entries are the firm's.
Nothing in Lodgr lists the entries yet: whoever runs the database reads them in its table `audit_events`.

The links show what was changed or taken out in between, unless somebody with access to the database computed the
hashes from there on anew. They do not show that the newest entries are gone. For both, keep anchors: the `audit_hash`
in the record of each export of a return, which covers the entry of that export and all before it.

- **Copy it out when you export,** from the answer to the export, and keep every one outside Lodgr, for example beside
  the exported file. Later the return shows under `exports` what the log has by then: a hash copied from there says
  nothing about the time before, and `null` means that the log has lost that export's entry, or that somebody changed
  it so that it cannot be read.
- **To check,** a partner or manager calls `GET /api/audit/verify?anchor=<audit_hash>`. Check the older ones too: only
  they may show what was changed before a newer one was copied.
- **`ok` true:** no entry up to that export's was changed or taken out since you copied the hash. Entries after the
  newest anchor you kept can still be gone, changed or made up.
- **`ok` false, `anchor_found` true:** some entry was changed, added or taken out, before or after that export.
- **`anchor_found` false:** that export's entry was taken out or altered, alone or with others, by hand or because an
  older backup was put back. Or the hash is not that of an export of your firm: copied wrongly, another firm's, or
  another entry's.

Every refused approval and every refused export is in the log too (since December 2026), whatever the reason: the
role, the four-eyes rule, an old version, red flags that were not acknowledged, a withdrawn document, an older
computation, no valid approval, another dry run, or a return the firm does not have.

- **The entry**, `return.approval_refused` or `return.export_refused`, has the user's id, the return's id, the version
  they asked for and the reason they were given, with PAN, Aadhaar, TFN and bank numbers masked. Nothing else they
  sent is kept. An id that cannot be a return's is recorded as `unknown`.
- **A return the firm does not have** (`404`) is in the log of the firm of the person who asked, and only there. The
  entry is the same whether another firm has that return or nobody does.
- **Not in it:** requests without a valid token, requests Lodgr could not read or had no room or time for, and other
  steps that were refused, such as a request for review.
- **There is no limit:** the same request sent a thousand times is a thousand entries, of about 0.7 kB each.
- **If an entry cannot be written,** the person gets the same answer, and the server's log says "the audit log lacks
  an event" and names the return, but not the person.

**When the database is away.** The worker waits for it, trying again after 1 second and then less often,
but at least every 30, and goes on by itself; its log says when that began and ended. Queued tasks lose
nothing. The task it was working on loses one of its three attempts. It runs again about ten minutes after it
was begun, as the next one that a free worker takes; so does a task whose worker ended in the middle. A finished
one is never undone. With `make up`, Docker starts any service that ends again, also after a reboot, until you
stop them (Ctrl-C or `make down`). If one keeps restarting (`docker compose ps`), its log says why.

**Is anybody working on it?** Lodgr accepts uploads and tasks also when no worker runs; they then stay `queued`.
`GET /api/queue` tells the firm's staff, in any role, how its own tasks stand:

```
{"waiting": 2, "oldest_waiting_since": "2026-09-30T09:15:02.123456Z", "running": 0}
```

- `waiting`: tasks a worker could take now, and none has. `oldest_waiting_since` says since when the first of them
  could have been taken (UTC), or `null` if none waits.
- `running`: tasks a worker is at work on. One that is not finished ten minutes after a worker took it counts as
  waiting again, from the end of those ten minutes: that worker is taken to be gone.
- **Not counted:** finished and failed tasks, and one that went wrong and is to be tried again later, until that time
  comes (after 30 seconds, the second time after 60).
- **What it does not say:** whether a worker runs. A worker does one task at a time and a Health Check may take nine
  minutes, so some waiting is normal; and if several firms share one Lodgr, it may be busy with another firm's tasks,
  which the answer does not show either.
- **What to do:** if the wait grows while `running` stays at 0, look whether the worker runs and what its log says
  (`docker compose ps` and `docker compose logs worker` with `make up`; without Docker, `python -m app worker` starts
  one). `GET /healthz` says only that the API answers.

**Withdrawing a document.** A file uploaded by mistake, or replaced by a better one, is withdrawn by a
partner or manager with their own token; the reason (1 to 400 characters) is required:

```
POST /api/clients/{client_id}/documents/{document_id}/withdraw   {"reason": "..."}
```

- **From then on** no run reads it: every result is what it would be had it never been uploaded, also for
  a task that was already waiting. Nothing is run again by itself: ask for the reconciliation or the draft
  again.
- **Kept:** the document stays in the client's list, marked `withdrawn` (when, by whom, why), and its
  content can still be opened, because earlier results cite it. The audit log records who, when and why.
  PAN, Aadhaar, TFN and bank numbers in the reason are masked before it is stored. A client user sees only
  that the document was withdrawn, and when.
- **No undo:** upload the file again. It is a new document and is read. If the same file was uploaded
  twice, withdraw both uploads.
- **Earlier results are flagged, never changed:** each task, return and export record lists in
  `withdrawn_documents` the documents it used that have been withdrawn since. Redraft a flagged return; the
  new version is flagged only if it still uses one. A file that is only named because it was not read, by a red
  flag of a return or in the `unread_documents` of a reconciliation, was not used (see "Red flags of a draft" and
  "Files that a reconciliation did not read").
- **A flagged return goes no further:** nobody can send it for review, approve it, export it or export it
  again (`409`, with the ids of the documents and what to do). Upload the right file if there is one, then
  redraft. A return in review has to be reopened first; one that was approved or exported has to be
  reopened, redrafted and approved again. Its old approval stays on record but no longer counts, and a file
  exported before can still be downloaded. A redraft is refused while figures are entered by hand: clear
  them first. If the document gave no figure and was only why some are unknown, you can enter those by hand
  instead: once the last of them is entered, the return is no longer flagged for that document, even if other
  figures are still unknown. If it is still flagged when no figure is unknown, the document gave at least one
  figure, or the return was drafted before Lodgr recorded this for each figure (added in December 2026): clear
  the figures entered by hand and redraft it.
- **Results from before this feature** have `sources_recorded: false`: Lodgr had not recorded every file
  they used, so only the documents they name are checked, and only those stop a return. For these an empty
  `withdrawn_documents` does not prove that no withdrawn document was used; run or redraft them again to be
  sure.

**Results of an older computation.** A fix can change how a figure is computed, or add a red flag to it. Each
task, return and export record therefore says in `older_computation` whether the computation that made it has
been corrected since. It also says `true` when Lodgr has no record of which one made it: that is so for every
reconciliation, draft and export from before this was added (December 2026), so at the first start after that
upgrade all of them are flagged.

- **A flagged return goes no further:** nobody can send it for review, approve it, export it or export it again
  (`409`, with what to do) until it is redrafted. A return in review has to be reopened first; one that was
  approved or exported has to be reopened, redrafted and approved again.
- **Only a redraft clears it,** also when it gives the very same figures. Entering figures by hand does not,
  not even all of them, and a redraft is refused while there are any. The answer names them: note them down,
  clear them, redraft, and enter them again if they still apply.
- **A reconciliation** is not redrafted. Ask for it again: the new result is not flagged, the old one stays so.
  Running it again does nothing for a draft, which does its own match.
- **Nothing stored changes:** the old figures, approvals and exported files stay as they were, and a file
  exported before can still be downloaded, with its flag.
- **What a person still has to do:** the flag does not say which figure was wrong, or whether any was. If a
  flagged export has already been filed, redraft the return and make a dry run: its report compares the new
  figures with the ones last exported. If they differ, correct the filing through the portal; Lodgr cannot.
- **A changed rule pack does not set the flag.** Redraft a return yourself if a rule it uses has changed.

**Files that a reconciliation did not read.** A reconciliation can be `ok` and still be wrong because one of the
client's files was not read: payments that are in it look as if nobody had booked them, or the closing balance is not
the bank's. So each run of kind `bank`, `gstr2b_itc` or `ledger_vs_feed` that is `ok` or `unknown` lists these files in
`data.unread_documents`, each with its `document_id`, and its summary says how many there are. `[]` says that there was
none.

- **What is listed:** every file of the client that Lodgr does not recognise (`doc_type` `unknown`) or had not looked at
  yet, whatever it is about and whatever the period, because Lodgr cannot tell what is in it. And every file that the run
  needs and that Lodgr recognises but cannot read: all of them, also where `missing` names only the first.
- **What is not:** a file that Lodgr recognises and this kind of run does not need, such as a purchase register beside a
  bank reconciliation; an old upload, if Lodgr recognises the same file on another one; and the Tally exports of a `bank`
  run that stopped before it read them.
- **What to do:** open each file (`GET /api/clients/{client_id}/documents/{document_id}/content`), and do so before you
  book anything that the run calls missing. If it belongs here, upload it in a form that Lodgr reads. Then have a partner
  or manager withdraw the one that cannot be read (see "Withdrawing a document"), and ask for the reconciliation again. If
  Lodgr had only not looked at the file yet, just ask again.
- **What it costs:** a letter or a scanned bill is listed in every reconciliation of the client, of each kind and period,
  until somebody withdraws it. Withdrawing it flags no earlier result, as none used it.
- **It is information only.** No figure, no category and not whether a run is `ok` depends on it, and nobody has to
  acknowledge it.
- **Results from before this was added (January 2027)** have no such list, so they do not say whether a file was left
  out. Ask for the reconciliation again to find out.

**Xero bank reconciliation (Australia).** `reconcile.requested` with kind `ledger_vs_feed` reads these
facts from the client's profile (`PUT /api/clients/{client_id}/profile`, body `{"profile": {...}}`,
which replaces the whole profile):

- `xero_organisation`: the client's Xero organisation. Required.
- `xero_bank_account`: the Xero account code, as text (`"090"`), of the bank account the uploaded
  statements belong to. Required when the organisation has more than one bank account, because a
  statement does not say which account it is for; without it, or if it is not one of the
  organisation's bank accounts, the run is `unknown` and reports `profile.xero_bank_account`. Only
  that account is reconciled, so upload only its statements, and withdraw one uploaded by mistake. With
  one bank account it is optional.

The bank statements are CSV files with the columns `Date,Description,Debit,Credit,Balance` (dates
DD/MM/YYYY). What they have to be together, and what Lodgr says of them, is under "The bank statements"
below. The balance may be blank, which says nothing: a line that only one copy states has that balance, and
where no shared line is stated on both, the balances around them decide whether it is one payment or two.
Several statements of one day may be uploaded without balances: each stands where the stated balances leave
room for it, alone or with others between two statements whose gap they close, or before or after the others,
and a break is named only if no such order runs on. If there are more than eight of one day, not every order
is tried. Still keep the Balance column filled: without it Lodgr cannot check the lines, often cannot tell a
repeated line from a second payment, and may take statements that close a gap by chance for the one that is
missing there (`placed_by_fit` says where that may be, but only within one day). A missing month does not show
either where no balance is stated before it or none after it.

Figures are in the bank account's own currency (`data.currency`), never converted. If Xero states no
currency for the account or its transactions in the period, or states different ones, the run is
`unknown`.

**Tally bank reconciliation (India).** `reconcile.requested` with kind `bank` compares the bank statements of one
account with one ledger in Tally. It reads these facts from the client's profile (set as above):

- `tally_bank_ledger`: the name of the Tally ledger that is the bank account, exactly as in Tally. Required.
- `tally_company`: the company to ask the Tally connector for. Only needed if no Tally export (XML) is
  uploaded; if one is, the connector is not asked.

The Tally export is the XML file with the vouchers of the period, as it comes out of Tally:

- **Do not change it.** Before each word that it reserves (`Primary`, `Not Applicable`) Tally writes a character that XML
  does not allow. Lodgr reads the file all the same, and by that character it tells a name of Tally's own from the same
  name made up by the firm. So leave it in. Nothing else is repaired: a file that is cut off, or that is no XML any more
  after somebody edited it, is not read. Export it again.
- **It holds at least one voucher.** Without one (a list of ledgers, or a time without entries) it is not recognised. Nor
  is one in which Tally says that the request failed (its header has a `STATUS` other than 1), as it may be only a part.
- **How to see that a file was not recognised.** In the list of the client's documents
  (`GET /api/clients/{client_id}/documents`) its `doc_type` is `unknown`. Nothing in it counts, and every run says so (see
  "Files that a reconciliation did not read"). A run without any export asks the Tally connector, or is `unknown` and
  reports `document.ledger_export` if there is no `tally_company`.
- **Exports uploaded before this was added (January 2027)** were not recognised with such a character in them. They stay
  `unknown`: upload the same file again, and then ask for the reconciliation again. The old upload does no harm and need
  not be withdrawn. One that was read then although its `STATUS` is not 1 makes a run `unknown` now, which names it: a
  partner or manager withdraws it, and a complete one is uploaded. Lodgr flags every `bank` run from before (see "Results
  of an older computation").

The bank statements are CSV files with the columns `Date,Narration,Chq./Ref.No.,Value Dt,Withdrawal
Amt.,Deposit Amt.,Closing Balance` (dates DD/MM/YYYY, amounts without commas). A statement does not say which
account it is for, so upload only those of this one. Every row needs its date and its closing balance: a file
in which one is blank is not read, and the run is `unknown` and names the file. The rest is the same for both
countries:

**The bank statements (Australia and India).** A file may list the oldest or the newest line first, and the files
may be uploaded in any order. Together they must be one continuous record of the one account: each stated
balance follows from the one before it. They may overlap (a quarter on top of its months, or the same export
twice); shared lines are counted once, unless the balance came back to where it was (a fee refunded and charged
again) and they may as well be two, also with lines of other statements of that day between them: then the run
is `unknown`, except where the shared lines net to nil. The same goes where too many statements of one day
overlap to try them all. Also upload a statement that reaches past each end of the period if there is one: only
then does a missing first or last month show.

Upload statements that hold whole days, as a monthly one does. An export made during the day, or one of the last
so many transactions, can begin or end in the middle of a day. If the balance came back to where it was on that
day (a charge and its refund), an `ok` run can then have a line too few or too many, the total can be wrong,
and no finding says so.

A row that states a balance and moves nothing (no amount, or 0.00) is an opening or closing balance. It is no
line: it is never a mismatch, and a month that has nothing else counts as one without a line. But Lodgr reads
what it says, so leave these rows in the file:

- Its balance has to run on with the other balances in its file, or lines are missing from that file.
- It shows which way the lines of a file of one day run. A payment and its reversal fit both ways, and without
  such a row the opening and closing balance may stay empty. It takes a row at each end of the lines, or one that
  bears the date of that day or of the day before. A single row of any other date settles nothing, as it may be
  the balance of another time.
- Australia: where the first or the last line of the file has no balance, the row gives it, if another balance in
  the file agrees with the row. A row with neither an amount nor a balance may be a payment whose amount is
  lost: the file is not read, and the run is `unknown` and names it.

The same statement saved without these rows is still a repeat and counted once.

`data.statement_findings` says what was found, with the lines concerned and what to do:

| Finding | Run | Meaning |
|---|---|---|
| `balances_do_not_run_on` | `unknown`; `ok` if one of the two lines is outside the period | Between these two lines the balances do not run on. Mostly a statement is missing there: upload it. Or one of the two statements, or (Australia) one without balances that has a line between them, is of another account: withdraw it. Or one lacks lines, as mostly where both lines are in one file: upload a complete one, then withdraw the incomplete one. If the balances still do not run on, the cause is elsewhere: upload one statement with all its balances for the whole period, a day before it and a day after it (days with lines), and withdraw each other one whose lines are all on it. `difference` is the net movement that is missing. |
| `repeat_not_settled` | `unknown` | Two statements have a line of the same date and amount, and the balances do not tell whether it is one payment or two. One statement with every balance that covers the whole period, a day before it and a day after it (days with lines) settles it; a shorter one, from the day before these lines to the day after, mostly does. Or withdraw the statement that is a repeat or of another account, or (Australia) each one without balances once a statement with balances has all its lines. If the run is still `unknown` then, withdraw each other one too whose lines are all on that statement. |
| `no_line_in_period` | `unknown` | No statement has a line in the period. |
| `repeated_lines` | `ok` | These lines are also on another uploaded statement and were counted once. |
| `balance_not_stated` | `ok` | Australia only. No balance checks these lines. One statement with every balance that covers the whole period, a day before it and a day after it (days with lines) checks them; a shorter one, from the day before these lines to the day after, mostly does, but can make the run `unknown`. |
| `line_order_not_settled` | `ok`; also beside a break of that day | These lines of one day run on in more than one order (a receipt and its reversal, say, or statements without balances that fit in more than one place), or there are too many to try every order. The opening or closing balance is left empty (`null`) if it depends on that. One statement with every balance that covers the whole period, a day before it and a day after it (days with lines) settles it; a shorter one, from the day before these lines to the day after, mostly does, but can make the run `unknown`. |
| `placed_by_fit` | `ok` | Australia only. These statements state no balance and stand where they do only because they fit the balances on the other statements of that day. If one more statement of that day is missing, that would not show, and the totals would lack its lines. One statement with every balance that covers the whole period, a day before it and a day after it (days with lines) settles it. Without this finding a statement may still be missing. |

An `unknown` run reports `document.bank_statement` as missing and gives no figures. A single statement
of the wrong account cannot be detected; once you notice it, withdraw it and run again.

**What a purchase or sales register has to look like (India).** Each is a CSV file (UTF-8) that begins with the names of
its columns:

| Register | Columns |
|---|---|
| purchases | `Supplier GSTIN,Supplier Name,Document Type,Document Number,Document Date,Place of Supply,Taxable Value,IGST,CGST,SGST,Cess,Total` |
| sales | `Customer GSTIN,Customer Name,Document Type,Document Number,Document Date,Place of Supply,Supply Type,Taxable Value,IGST,CGST,SGST,Cess,Total` |

- **The columns may stand in any order.** Lodgr goes by their names. Upper and lower case in a name and spaces around it do
  not matter. A name that differs in anything else is another column ("Taxable Amount").
- **All of them have to be there, each once, and no other.** With a column more, one missing or one twice the file is not
  read as a register. A column more can change what a line means ("Cancelled", "Reverse Charge", "Amount in USD"), so Lodgr
  does not pass it over. Take it out, also an empty one at the end, and upload the file again. If it marks lines that do not
  count, take those lines out first: without the column Lodgr counts every line as it stands.
- **Every line has a cell for each column,** so a name with a comma in it stands in quotation marks. With a cell more or less
  in one line the file is not read as a register either.
- **What the columns hold.** Dates are DD-MM-YYYY. Amounts are plain numbers, also on a credit note: no minus sign, no commas,
  at most two decimals, and 0 where there is none. The document type is `Invoice`, `Credit Note` or `Debit Note`, the supply
  type `Taxable`, `Zero Rated`, `Nil Rated`, `Exempted` or `Non-GST`. Every purchase needs a supplier GSTIN of 15 characters
  and a document number. If one line has anything else there, the whole file cannot be read: the figures that need it stay
  empty, and `missing` names the file, as does a red flag of the return (see "Red flags of a draft"). What is in
  the other columns is not checked.
- **`Total` is in no figure.** It is the sum of the line's amounts, or of all lines of the document, and may be rounded to a
  whole rupee or left empty. A return has a red flag for the lines where it is anything else, because a file that was cut
  short can look like that (see "Red flags of a draft").
- **A spreadsheet can exchange day and month.** If it reads dates month first, it takes 02-09-2026 for 9 February and saves it as
  09-02-2026, but leaves 18-09-2026 as it is. Lodgr takes each date as it stands. A return has a red flag for lines whose dates
  look exchanged (see "Red flags of a draft").
- **A quotation mark (") at the start of a cell hides lines** if somebody only typed it, in whatever column. The cell runs on to
  the next mark, over commas and ends of lines. So two ditto marks for "the same customer" hide the amounts of the first of
  the two lines and every line between them. Lodgr does not read such a file, and the summary of the draft's task
  (`GET /api/tasks/{task_id}`) says on which line the cell begins; the names of the columns are line 1. Look at that line in a
  text editor, as a spreadsheet does not show what is wrong. Put the name itself in place of every such mark, upload the file
  again, and only then withdraw the old one. Names and addresses over several lines are read, and so are the marks that a
  spreadsheet writes itself. But if a sale or purchase has such an address, a document type or a supply type may not stand
  alone in it, or in another of its cells, between commas or on a line (`Peenya, Invoice, Bengaluru`). Matches and drafts from
  before this was added (January 2027) left hidden lines out without a word. Lodgr flags them (see "Results of an older
  computation").
- **How to see that a file was not recognised.** In the list of the client's documents
  (`GET /api/clients/{client_id}/documents`) its `doc_type` is `unknown`. Nothing in it counts. A return that is drafted then
  has a red flag for it, also if there is another register for the month (see "Red flags of a draft"), and a `gstr2b_itc`
  run lists it (see "Files that a reconciliation did not read").
- **Registers uploaded before this was added (January 2027)** were recognised only with their columns written and ordered as
  above. One that was not stays `unknown`: upload the same file again, and then draft the return again. The old upload then
  does no harm and need not be withdrawn.

**A purchase in several lines (India).** Many books have an invoice in one line for each tax rate or item, and GSTR-2B has it
once, with the sums. Lodgr adds up the lines of a purchase register that have the same supplier GSTIN, document type, number
and financial year and are dated in the month. If the sums are what GSTR-2B has, to the paisa, the ITC is in the figure, and the
match and Table 4(A)(5) cite every line. A credit or debit note in several lines is matched in the same way.

- **If the sums are not the same,** the lines still match if one of them alone is what GSTR-2B has, or those with tax are
  (exempt goods can be missing in GSTR-2B), or the document is booked twice or more often, line for line. It counts once. The
  other lines are one entry `missing_in_gstr2b` in `mismatches`, which says that GSTR-2B has the document.
- **If nothing matches,** the document is one entry in `mismatches`, with the sums, how many lines there are and what to do. A
  line may have a wrong amount or be missing. One that is dated in another month is not added: the entry says in which month
  there are more.
- **All lines of a document have to be on one register.** If two registers for the month have different lines of it, there is no
  ITC figure (see the next paragraph).
- **Results from before this was added (January 2027)** left the ITC of such a purchase out, so Table 4(A)(5) can be too low.
  Lodgr flags them (see "Results of an older computation").

**Several purchase registers for a month (India).** The `gstr2b_itc` match, and Table 4(A)(5) of the
GSTR-3B draft with it, reads every purchase register the client uploaded and puts together those with rows dated in
the period: one for each branch or half-month, an export that was saved again, or parts of the month beside the whole.
A document is one supplier GSTIN, type, number and financial year. Numbers that differ only in
upper and lower case are one document, also when compared with GSTR-2B, because GSTR-1 ignores case too
([GSTN advisory of 4 April 2025](https://www.gst.gov.in/newsandupdates/read/592)); a practising CA still has to
confirm this. They are shown as written, and the run says where it mattered. A number with other leading zeros
or inner spaces is another document. Every two registers must fit in one of the first three ways:

| Two registers | The match and Table 4(A)(5) | `data.register_findings` |
|---|---|---|
| have no document in common | every row counts | none |
| have the same documents, with the same dates and amounts | each document counts once | `repeated_documents` |
| the same, but one lacks some documents, and these are on further registers that have nothing in common with it (the month, and all its parts) | each document counts once | `repeated_documents` |
| give a document different dates or amounts, or book it a different number of times | `unknown` | `document_differs` |
| have documents in common, but one lacks others, and the other parts of the month are not there | `unknown` | `not_on_every_register` |

- **The order of the uploads never changes the result,** only which copy of a document is cited: the first. A shorter file
  can be an old export, or a new one after a purchase was taken out. So a fuller register that comes later in the month does
  not replace the earlier one by itself: withdraw the earlier one.
- **The same file uploaded twice** counts once. The run does not mention it; a return lists the second one as left out (see
  "What a return was made from"). If it is wrong, both uploads have to be withdrawn.
- **Within one register no line is taken for a repeat:** if it books a document twice, that is matched once, and the rest stays
  on hold (see the paragraph before).
- **If a register is withdrawn after the draft,** the return is flagged when it rests on that register: a row of it was
  counted, or it has the purchases that another part of the month lacks. A copy that was left out flags nothing.
- **What the files cannot show:** that a register is out of date, if no other has a document in common with it, or if all
  that do have the same mistake. A purchase that was taken out of the books since then still gives its credit if GSTR-2B has
  it. The same happens if that purchase is alone on an old register: the corrected one then looks like the other part of the
  month. So withdraw a register as soon as another one replaces it.

**When there is no ITC figure for this**, `missing` of the run and of the draft names the registers that do not fit
(`document:<id>`), and only those. So does a red flag of the draft (see "Red flags of a draft"). The summary of the
run says how many they are, and `data.register_findings` which rows are the reason and what to do:

- **One is the whole month and the other a part of it:** withdraw the part if all its purchases are on the whole, or upload
  the other parts. Never withdraw the whole while a part is missing.
- **Documents were added or taken out since:** withdraw the older register.
- **The same month is there in two sets of registers, say by branch and by half-month:** withdraw all of one set if all its
  purchases are on the other.
- **Documents in common are on one of them by mistake:** take them out of that one.
- **Two parts of the month overlap:** take them out of one of the two, so that they stay on the other.
- **The registers do not say the same of a document:** check the supplier's document: every register that is wrong or out of
  date has to be corrected or withdrawn. All lines of a document have to be on one register.

A partner or manager can withdraw a register, with a reason. Once a register is withdrawn, none of its purchases count, in
any month. So withdraw one only if every purchase on it that is right is also on a register that stays. If not, correct it
and upload it again first, and then withdraw the old one. Then run the match or draft the return again. See also
"Withdrawing a document".

**What else the match says of the registers.** `number_written_differently` lists in `documents` how the registers and
GSTR-2B write a number that differs only in upper and lower case, and the run's summary says how many there are. If two of
these numbers really belong to different documents, correct the wrong one in the books, upload the register again and then
withdraw the old one. For `booked_in_another_month` and `reported_in_another_month` see "An invoice that the books and
GSTR-2B have in different months". The GSTR-3B draft has these findings and `repeated_documents` in its `notes` (see
"Notes on a return").

Two different GSTR-2B files for one month leave the ITC without a figure too: withdraw the one that is not it.

Lodgr flags the results from before these rules were added (see "Results of an older computation"). Before January 2027
only a later register that lacked documents left the ITC empty, so an old register uploaded after the corrected one brought
back the credit of a document that had been taken out. Before December 2026 a number in other letters was another
document, so Table 4(A)(5) can be too low, or too high if it was a credit note's.

**Several sales registers for a month (India).** Table 3.1 of the GSTR-3B draft reads every sales register the client
uploaded and puts together those with lines dated in the period: one for each branch under the client's GSTIN or for each
half-month, an export that was saved again, or parts of the month beside the whole. (A branch in another State has a GSTIN
of its own and is another client.) A document is one type and number, whatever the upper and lower case.
Two registers say the same of it if it has the same lines on both, with the same date, customer GSTIN, place of supply,
supply type and amounts. Every two registers must fit in one of the first three ways:

| Two registers | Table 3.1 | `data.register_findings` |
|---|---|---|
| have no document in common, and nothing shows that a sale is on both under two numbers or in another form | every line counts | none |
| have the same documents, say the same of them, and these prove that it is one register | each document counts once | `repeated_documents` |
| the same, but one lacks some documents, and these are on further registers that have nothing in common with it (the month, and all its parts) | each document counts once | `repeated_documents` |
| do not say the same of a document | `unknown` | `document_differs` |
| are one register by what they have in common, but one lacks documents, and the other parts of the month are not there | `unknown` | `not_on_every_register` |
| can have the same sales, or different ones that only look alike or come to the same total; also one register and several others together | `unknown` | `perhaps_one_sale` |

- **What proves that two files are one register.** A numbered document in common that names a customer's GSTIN; or
  documents in common whose lines, added up by day, come to enough different totals. Two shops can both have a bill 1, a line
  "CASH" for the same amount, or the same bill every week, so a few bills to consumers prove nothing.
  - **A customer's GSTIN** is one with the right check character: "URP", fifteen zeros or "NOTREGISTERED00" in that column is
    none. Nor is the client's own, the one on its record in Lodgr: nobody is their own customer, though it may stand beside
    sales to consumers. Another registration of the same firm is a customer like any other.
  - **Enough** is six if all these days are in one month. If not, it is one more than there are weeks, a week that has begun
    counted as one, in the period of the return or from the first of these days to the last, whichever is longer: 15 in a
    return for July to September.
- **When the numbers differ, but the sales may be the same,** nothing is added up. Any one of these is enough:
  - Two numbers differ only in leading zeros or spaces (0041 and 41).
  - But for the numbers, a line for a registered customer is on both registers, or half or more of the lines of the
    shorter register are on the other one, and as often.
  - One register comes to the same as another one, or as several others together: in all its lines, or in its sales of a
    supply type without a customer GSTIN. So do the books beside the bills of a till or of several shops, and one month out
    of two programs that date it differently. The registers must have a day in common and, if both name customers, the same
    ones. A total dated the last day of a month, or one line for many bills, stands for the days before it too.
  - A line without a customer GSTIN is the total of a till: of all its bills or, on four days or more, of the bills of that
    day. So it is in books that have other sales to consumers as well.

  "The same" allows for rounding: 5.00, or more for a long register. Shops that are really separate can come to the same by
  chance, above all with subscriptions or rents at a few fixed prices, or with a register for each day. They need one
  register with all their sales.
- **The same file uploaded twice** counts once if it proves one register in this way, with all its lines, those of other
  months too, or with those of the period alone. If not, because it has only a few bills to consumers, or one a week for three
  months, Lodgr cannot tell a second upload from a second shop, and the table is empty.
- **Within one register nothing is merged:** all its lines count, also two that are alike.
- **No more than 60 registers.** If more have lines dated in the period of the return, none is compared with another, and
  Table 3.1 is empty: to compare hundreds of them can take minutes, and no other firm's work is done in that time. 21 branches
  with a register for each month have 63 in a quarter, and two shops with one for each day have 62 in a month of 31 days.
- **The order of the uploads decides nothing.** A shorter file can be an old export, or a new one after a cancellation.
- **If a register is withdrawn after the draft,** the return is flagged when it rests on that register: a line of it was
  counted, or it has the sales that another part of the month lacks. A copy that was left out flags nothing.

**When Table 3.1 is empty for this**, `missing` of the draft names the registers that do not fit (`document:<id>`), and only
those, and so does a red flag (see "Red flags of a draft"). The summary of the draft's task
(`GET /api/tasks/{task_id}`) says how many they are, and `data.register_findings` which lines are the reason and what to do:

- **One is the whole month and the other a part of it:** withdraw the part if all its sales are on the whole, or upload the
  other parts. Never withdraw the whole while a part is missing.
- **All sales of a register are on one that stays:** withdraw it. That is so for a copy, for every part of the month beside the
  whole, and for the bills of a shop beside the books that have their total: withdraw the bills, not the books.
- **Documents were added or cancelled since:** withdraw the older register.
- **Only some sales of a register are on another one too:** take them out of one of the two, so that they stay on the other.
- **These are different sales:** upload one register that has each sale of these registers once, and then withdraw those it
  replaces: all lines of one register are counted.
- **There are more than 60:** first upload registers that have the sales of several of these, each sale once, and then
  withdraw those they replace; or withdraw those that are not needed. `missing` has `limit.sales_registers` then and names no
  register, and there are no findings.

A partner or manager can withdraw a register, with a reason. Once a register is withdrawn, none of its sales count, in any
month. So withdraw one only if every sale on it that is right is also on a register that stays. If not, correct it and upload
it again first, and then withdraw the old one. Then draft the return again. See also "Withdrawing a document".

**What the files do not show.** A register that is missing altogether is not noticed. So compare the registers that the return
was made from, and those it left out, with what the client sent (see "What a return was made from"). A register that came
after the draft is in the return's `later_documents`. Two shops whose bills to consumers are alike in every line, on enough
days to prove one register, count as one; so do two registers alike in every line, if one invoice number to a registered
customer on them stands for two supplies (rule 46(b) does not allow that). A register whose documents were all cancelled or
issued again since is added to the newer one. A practising CA still has to confirm these rules. GSTR-3B drafts from before
this was added (December 2026) are flagged (see "Results of an older computation"): two different registers left their Table
3.1 empty. So are those from before January 2027: the client's own GSTIN was a customer's then and six days were always
enough, so two shops could count as one.

Some sales count twice, and nothing says so:

- the bills of a till, and books that have other sales to consumers as well, if these have a line for each week, each tax
  rate, each way of payment or for fewer than four days, or one line for all bills that has neither the date of the last
  bill nor the last day of a month;
- a month from two programs, if each dates all invoices on one day, but not on the same day (rents on the 1st and on the
  2nd), or if they date them differently and one has many wrong customer GSTINs;
- one line on each register: a bill and the books' line for it under another date, or the cash sales of half a month and
  those of the whole month under two names;
- the invoices of some shops, and a list of all shops with one line for each customer;
- the bills of more than eight shops, and books that have some of these shops, but not all or all but one;
- a till that rounds the tax down on every article, and the books, with more than about twenty articles a bill;
- a part of a busy shop's bills, exported again with other numbers, that is not a number of whole days (its card sales, for
  example), or half a month, if its dates differ too or its GSTINs are missing;
- the same sales on several registers on both sides, such as the tills of three shops and the two halves of the books;
- an old export that has other numbers than the new one and also other contents (amounts, dates, a line twice).

**GSTR-2B documents Lodgr does not decide (India).** The `gstr2b_itc` match covers B2B invoices, credit notes
and debit notes. Four kinds of document are set aside until a practising CA has ruled how Lodgr should treat
them:

| Set aside | In the GSTR-2B | `missing` names |
|---|---|---|
| reverse-charge invoices and notes | `b2b`, `cdnr` with `rev` "Y" | `ruling.gstr2b_reverse_charge` |
| amendments of earlier documents | `b2ba`, `cdnra` | `ruling.gstr2b_amendments` |
| ISD credits | `isd` | `ruling.gstr2b_isd` |
| imports of goods | `impg`, `impgsez` | `ruling.gstr2b_imports` |

- The run is `unknown`. `data.not_matched` lists each of these documents with its place in the GSTR-2B and the
  purchase register rows of the same supplier GSTIN, number and type. None of them is in `matched`,
  `mismatches` or `totals`; everything else is matched as usual.
- A row booked under another GSTIN, number or type cannot be recognised as such a document's. It is held as
  `missing_in_gstr2b`, never eligible, and is still in the register's total and the ITC on hold.
- Table 4(A)(5) of the GSTR-3B draft is `unknown` for the same reasons. The preparer works it out with the
  CA and enters it by hand; it is then flagged as untraced, and the approver has to acknowledge that. They also see
  which documents awaited a ruling, in the red flag `drafted_without_figure` (see "Red flags of a draft").
- A GSTR-2B with any other kind of document in it, or with an invoice or note that does not say whether it is
  under reverse charge, is not read: the run is `unknown` and names the file.
- **Results from before this was added (December 2026)** may count a reverse-charge invoice or note as ordinary
  ITC, in the match and in Table 4(A)(5). Lodgr flags them and stops such a return until it is redrafted (see
  "Results of an older computation"). It does not look for the months concerned: if a GSTR-3B was already filed
  for a month whose GSTR-2B has an invoice or note with `rev` "Y", check its ITC with the CA.

**Red flags of a draft.** If a client has files that Lodgr could not read, files that contradict each other, or a register
that may have been cut short or whose dates look wrong, a draft has a red flag for them. It also has one if anything else left
a table or a BAS without a figure. The approver has to acknowledge it, so nobody approves the return without having been told
that something may not be in it, or what Lodgr had no figure for. The flag changes nothing else: no amount, and not what
`missing` says.

| Red flag | It is on | It names |
|---|---|---|
| `document_not_read` | the first figure of the return: `3.1(a).taxable_value` of a GSTR-3B, `G1` of a BAS | every file of the client that Lodgr does not recognise (`doc_type` `unknown`) or had not looked at yet, whatever it is about, because Lodgr cannot tell which return it belongs to; and every register and GSTR-2B that this draft had to read and could not |
| `documents_do_not_fit` (GSTR-3B) | the first figure of a table that is empty for it: one for Table 3.1, one for Table 4(A)(5) | the sales registers, purchase registers or different GSTR-2Bs for one month that contradict each other, the same as `missing` |
| `total_is_not_the_sum` (GSTR-3B) | the first figure of a table, known or not: one for Table 3.1 and its sales registers, one for Table 4(A)(5) and its purchase registers | the lines whose `Total` is not the sum of the line: those dated in the period, and the last line of the file |
| `dates_look_wrong` (GSTR-3B) | the same figures as `total_is_not_the_sum` | the lines in which day and month look exchanged or the year looks wrong, if with the other date they would come into the period or leave it |
| `drafted_without_figure` | the first figure of a table of a GSTR-3B, or the first label of a BAS, that is empty for any other reason | in its message each reason that `missing` has for the table or the BAS, in words; and the lines of a supplier's credit note that is not matched, or of a document that awaits a CA's ruling: in GSTR-2B and, if it is there too, in the register |

- **What the approver sees.** `flags` of the figure has the flag. Its `message` says how many files or lines there are and what
  to do, and its `lineage` has the `document_id` of each and, for a line, where it is in the file (`line:3`; the header is
  line 1): open the file with `GET /api/clients/{client_id}/documents/{document_id}/content`. To approve, they name the figure
  in `acknowledged_flags`, once for all of its flags. The export has the name of the flag, not the files.
- **What to do with a file that was not read.** Open it. What is wrong in a register or GSTR-2B, and where, is in the summary
  of the draft's task, for up to five files of each table; a match says it of the first. If the file belongs in the return,
  upload it in a form that Lodgr reads (see "What a purchase or sales register has to look like (India)"). Then have a partner
  or manager withdraw the one that cannot be read, and draft the return again. If it has nothing to do with a return, a letter
  for example, withdraw it too: until then every draft for this client has the flag. If Lodgr had only not looked at it yet,
  draft again.
- **What to do with files that do not fit:** see "Several purchase registers for a month" and "Several sales registers for a
  month". Of two different GSTR-2Bs for one month, withdraw the one that is not the portal's.
- **What to do about a `Total` that is not the sum.** If a file breaks off inside the last cell of a line, Lodgr can still read
  it and sums the lines that are left; only that `Total` shows it. So open the file and see whether it is whole. If it is not,
  or an amount is wrong, upload the right one, have a partner or manager withdraw the old one, and draft again; until then the
  flag stays. Otherwise the reason is something else, such as freight, tax collected at source, a larger round-off or commas in
  the number. What is only in the `Total` is in no figure. The flag is not there for a difference of up to 1.00, for the total
  of a document on each of its lines, for `Total` left empty (but on the last line alone), or for a register with lines of one
  other month only. A file that breaks off at the end of a line does not show it: compare the number of lines with the books.
- **What to do about dates that look wrong.** Compare the dates of these lines with the invoices or the books. If day and month
  were exchanged, lines of the 1st to the 12th are missing in this return, and lines of other months are in it. Then export the
  register again from the books, with the dates as DD-MM-YYYY, and upload it without saving it in a spreadsheet first. Have a
  partner or manager withdraw the old one, and draft again. Until it is withdrawn the flag stays, as its lines still count in
  other months. If the dates are right, acknowledge the flag.
- **How sure the flag for dates is.** Dates after the 12th cannot be exchanged, so they show which months a register is about,
  and the others are compared with them; if a file has none, with those of the client's other registers of the same kind. This
  is reliable for a shop that sells on most days. With few invoices it can be wrong either way: a right sales register with
  five a month has the flag in up to 1 return of 400, with two in 1 of 50, and with one in up to 1 of 8, and a right purchase
  register with five to twenty in up to 1 of 130, as bills can come late; and about 1 in 10 of those with five that were
  exchanged do not have it. It does not show for a register with lines in all months from January to December, for a mistyped
  month, or for rent that is due on the same day of each month.
- **What to do when something else left a table or a BAS empty.** The message says what: no register or GSTR-2B for the period,
  more than 60 sales registers, no GSTIN or Xero organisation on record, a credit note that is not matched, or whatever it is.
  Settle it, clear the amounts entered by hand if there are any, and draft again. If that is not possible, because a CA has to
  rule first or no rule is in effect for the month, enter the amounts by hand. The flag stays then, and says why Lodgr had none.
- **It stays until the next draft,** whatever is entered by hand, changed or cleared. So whoever approves amounts that were
  entered for a table still sees that the files for it contradict each other, or why else Lodgr gave no figure.
- **Withdrawing a file that was not recognised** stops no return, because none used it. One that `missing` names is why a
  figure is empty, and counts as used until the figure is entered by hand or the return is drafted again: see "Withdrawing a
  document".
- **If several registers or GSTR-2Bs cannot be read,** the flag names all of them, and `missing` the first for each table.
- **Not flagged:** a file that Lodgr recognises and this return does not need, such as a bank statement; and an old upload, if
  Lodgr recognises the same file on another one. A reconciliation has no red flags; it lists the files that were not read
  (see "Files that a reconciliation did not read").
- **Drafts from before this was added (January 2027)** have none of these flags, GSTR-3B and BAS alike. Lodgr stops them until
  they are redrafted (see "Results of an older computation").

**Notes on a return.** `notes` of a return (`GET /api/returns/{return_id}`) says what whoever reviews or approves it should
know of how its figures were made, though nothing is wrong. Today a GSTR-3B draft notes for Table 4(A)(5) that a
purchase register was repeated and its documents were counted once, and that document numbers were matched only because
upper and lower case is ignored; and the same two for Table 3.1 and the sales registers. For Table 4(A)(5) it also notes
invoices that the books and GSTR-2B have in different months (see below). Each note has a `code`, a
`message` with what to do if it is not right, the `fields` it is about and the lines it rests on (`lineage`).

- **A note is not a red flag.** Nobody has to acknowledge it. It is in no version, dry run, approval or export, so the
  approval does not show that the approver saw it.
- **Each draft sets the notes anew.** Nothing else changes them: no edit, upload, withdrawal, review or reopening.
- `[]` says that there was nothing to note, as for every BAS today. `null` says that nobody knows: the return was last
  drafted before this was added (December 2026). Draft it again to find out.
- Why a figure is unknown is never a note; that is in `missing`, and in a red flag (see "Red flags of a draft").

**Files that came after the draft.** `later_documents` of a return (`GET /api/returns/{return_id}`) lists the files of the
client that came after its last draft and may belong to it, such as the sales register of a second shop, a day late. Nothing
of them is in the return. So look at this list before you request a review, approve or export. Each entry has the
`document_id`, the `doc_type`, when the file was uploaded, and a `message`.

- **What to do:** open the file (`GET /api/clients/{client_id}/documents/{document_id}/content`). If it belongs in the return,
  draft the return again; if the return is no longer a draft, reopen it first, and clear the figures entered by hand. If the
  file was sent by mistake, have a partner or manager withdraw it (see "Withdrawing a document"). What to do about a return
  that was already filed on the portal is a question for a practising CA.
- **What is listed:** every file that Lodgr does not recognise or has not looked at yet. For a GSTR-3B also every sales and
  purchase register with a line dated in the period and every GSTR-2B for it, copies too. And every register and GSTR-2B of
  which Lodgr cannot tell the dates: it cannot be read, its last line has a `Total` that is not the sum while its lines are of
  several months, it has lines of more than 120 months, or it was uploaded before this was added (January 2027). And a
  register that has lines of the period only if day and month of its dates are exchanged, when they look so.
- **What is not:** a register or GSTR-2B of other months, a bank statement and a ledger export. A BAS takes its figures from
  Xero, so it lists no register and no GSTR-2B either. Lodgr does not work out whether a file would change a figure.
- **It stops nothing,** and nobody has to acknowledge it. It is in no version, dry run, approval or export, so the approval
  does not show that the approver saw it.
- **A file stays on the list** until it is withdrawn or the return is drafted again, also once the return is exported.
- `[]` says that nothing came. `null` says that nobody knows: the return was last drafted before this was added. Draft it
  again to find out.

**What a return was made from (India).** `made_from` of a GSTR-3B (`GET /api/returns/{return_id}`) lists the sales registers,
purchase registers and GSTR-2Bs that its last draft read: in `files` those for the period, and in `left_out` those that were
of no use for it. Of a register in `files` it has the first and last date, the number of documents and lines, and what they
come to, less credit notes: the `taxable_value`, or for purchases the `credit`, all taxes together. Look at three things
before you approve:

- **Is every branch there?** If the register of one never came, the tax is too low, and Lodgr cannot know that.
- **Do the dates reach the end of the month?** A register that ends on the 18th may have been exported too early.
- **What was left out?** In `left_out` each upload has a `reason`: nothing in it is dated in the period (`outside_period`), it
  is the same file as another one (`same_file`), or a GSTR-2B is not of the client's GSTIN (`other_gstin`). Only the ten
  uploaded last are there, and `not_listed` is the number of the others. Of a register in `files`, `outside_period` is what it
  has of other months, and `counted_on_another` what is on a register uploaded earlier too, and was counted there. For Table
  4(A)(5), `held` is what the purchase registers have and the figure has not, and `not_booked` the invoices and debit notes of
  GSTR-2B that the registers lack. The `gstr2b_itc` run for the month names these documents and says what to do.

Two sums have to come out. The `taxable_value` of all sales registers, less what was counted on another, is that of Table 3.1(a),
(b), (c) and (e) together. The `credit` of all purchase registers, less what was counted on another and what is held, is Table
4(A)(5). While a table has no figure its files are listed all the same, and nothing is said of what was counted on another,
held or not booked (`null`).

The list is no red flag: nobody has to acknowledge it, and it is in no version, dry run, approval or export. Only a draft
changes it. A file that cannot be read is not in it; a red flag names that. `null` in place of the list says that nobody
knows: the return was last drafted before this was added (January 2027). A BAS has `{}`, as its figures come from Xero.

**An invoice that the books and GSTR-2B have in different months (India).** An invoice of 28 August is in the August
books, and the supplier reports it only in September's GSTR-2B. Or they report it on time, and you book it with
September's papers. Lodgr compares the register rows dated in a month with the GSTR-2B for that month, so it takes this
ITC by itself in neither month. In which month it is claimed is a question for a practising CA. Until one has answered, no
figure changes, but Lodgr names the invoice, in both months:

- **In the month whose GSTR-2B has it** the `gstr2b_itc` run has the finding `booked_in_another_month`, and the GSTR-3B
  draft a note of that name for Table 4(A)(5). **In the month it is booked in** both are called
  `reported_in_another_month`. Each lists such invoices in `documents`, with the other month (`booked_in` or
  `reported_in`) and the ITC that is not in the figure (`credit`). In the note, an identifier in a document number, such
  as a PAN, is masked.
- **It is one credit.** The returns for both months can name it. Claim it once.
- **Compare the date first** if GSTR-2B has the invoice for the month of its own date. Then the date in the books may be
  wrong: the day of booking, or a typing mistake. Correct it, upload the register again, and only then withdraw the old
  one (see "Withdrawing a document"). Then the return for the month of the invoice takes the ITC by itself once it is
  drafted again. The run and the note say where a date can bring that.
- **If the date is right,** do not book the invoice again. Check first that its ITC was not claimed already, for example
  by hand in the other month. Ask the CA about the month, and until they have answered add the ITC by hand to Table
  4(A)(5). The figure is then flagged as different from the computation, and the approver has to acknowledge that.
- **Which documents:** an invoice or debit note with ITC available (`itcavl` "Y") and tax on it that is not set aside (see
  above), if the other side has the same document for an earlier or later month, with the same taxable value and taxes, in
  one line of the register or in several together. A number that comes back in the next financial year is another
  document.
- **Not named:** an invoice that one month has on both sides, as its ITC is in the figure of that month. And one that no
  other month has, or only with other amounts, without ITC to take, or set aside. What to do is then in the run's
  `mismatches`. Only of an invoice that is in no GSTR-2B Lodgr has do they say to ask the supplier to report it.
- **It can be overlooked:** it is a note, not a red flag, so nobody has to acknowledge it. Lodgr does not know what was
  filed, so the note is there also when the ITC was claimed already.

**A supplier's credit note that is not matched (India).** An invoice that GSTR-2B and the purchase register do not
agree on is left out, so the ITC is too low at worst. A credit note reduces the ITC, so leaving one out would make it
too high. While GSTR-2B has a credit note with ITC available (`itcavl` "Y") that the register does not have as the
supplier reported it, and there is tax on it in GSTR-2B or in the register, Lodgr gives no ITC for the period:

- **What you see.** The `gstr2b_itc` run and the four figures of Table 4(A)(5) of the GSTR-3B draft are `unknown`. `missing`
  of both names each such note as `match.gstr2b_credit_note:<supplier GSTIN>/<number>`, the number as GSTR-2B writes it.
  The run lists the note in `mismatches`, with both sides' amounts and what to do. The totals there are those of the
  documents that match, so `eligible_itc` is not the period's.
- **Way on 1: book it as reported.** Correct the books so that the register has the note with the supplier GSTIN, number,
  date and amounts of GSTR-2B, and upload the register again. The old one does not fit with it, so a partner or manager
  then withdraws the old one (see "Several purchase registers for a month"). Run or draft again.
- **Way on 2: enter Table 4(A)(5) by hand.** It is flagged as untraced, and the approver has to acknowledge that. They also
  see that a credit note was not matched, and where it is, in the red flag `drafted_without_figure` (see "Red flags of a
  draft"). This is the only way for a note dated outside the period, because only register rows dated in the period are
  compared.
- **Not affected:** a debit note or an invoice that does not match (its ITC is held), a credit note without tax on
  either side, one with `itcavl` "N" and one that only the register has. How the last two count is still a CA's to rule.
- **For now.** Whether such a note reduces the ITC all the same, and whose amounts count if the two sides differ, is for
  a practising CA to rule. Until then there is no figure.
- **Results from before this was added (December 2026)** left such a note out without a word on the return, so their
  Table 4(A)(5) can be too high. Lodgr flags them and stops such a return until it is redrafted (see "Results of an
  older computation"). If a GSTR-3B was already filed from one, run the match for that month and look for the note.

**BAS draft (Australia).** Lodgr drafts three labels from the client's Xero bank transactions: G1, 1A and
1B. `content.not_prepared` names the labels it does not draft; they have no figure, never zero, and a person
has to fill them in where they apply.

- **The list of labels is not confirmed yet.** It was put together without the ATO's own instructions at
  hand, and a practising CPA still has to check it. Until then compare it with the client's own BAS.
- **If a label has no figure,** `missing` says why, and so does a red flag on the first such label, also once the amount is
  entered by hand (see "Red flags of a draft").
- **Lines whose GST coding could not be checked**, because their account is not in the chart of accounts
  Xero returned or because they name none, are counted as they are coded. Each label they are counted in is
  flagged `gst_coding_unchecked`, with the lines. The approver has to acknowledge the flag, like
  `gst_coding_mismatch` (a line coded other than its account's default), and the export has it. Whether such
  a line may be counted at all is still a CPA's to rule.
- **Drafts from before this was added (December 2026)** have neither the flag nor the full list. Lodgr flags
  them as results of an older computation and stops them until they are redrafted (see there). If a BAS was
  already lodged from such a draft, compare it with the new one.

## How it is built

Three agent teams with one job each (see `CLAUDE.md` and `agents/`): Team 1 writes tests from
official sources and golden datasets whose results it worked out by hand (no CA or CPA has checked
them yet), Team 2 turns failures into issues, Team 3 fixes one issue at a time. A change reaches
`main` only through the merge gate.

| Milestone | Scope | Status |
|---|---|---|
| M0 | Skeleton: typed task queue, 8 agents (`not_implemented`), audit chain, simulators, gate | built |
| M1 | Health Check + Compliance Watchdog | built |
| M2 | Intake + Reconcile | built; open issues await CA rulings |
| M3 | Returns Prep with lineage and approvals | in progress |
| M4 | Notice Desk, Audit Assist, Practice Desk | not yet |
| M5 | Marketing site, docs, generated status page | site live at lodgr.harshagv.me; docs not yet |
| M6 | Tax Desk (India), final phase: law library, cited research, both Income-tax Acts, notice replies, GST return reconciliation, invoices, dashboard ([plan](docs/M6-PLAN.md)) | planned |

No connector has been verified against a live account; in production every connector refuses.
