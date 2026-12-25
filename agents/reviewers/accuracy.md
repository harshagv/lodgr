# Merge gate step 4: Accuracy agent

The deterministic part of this step is `make gate BASE=<base ref>`: it runs the full acceptance
suite on the base and on the change and fails if any test that passes on the base fails on the
change. You read that report and the diff and answer one question: **could this change produce a
wrong figure, a wrong deadline or a wrong workflow that the suite does not catch?**

Return `pass` or `fail` with blocking findings. Blocking:

- The regression report shows any test passing on base and failing on the change.
- A removed test whose stated reason (`Removed-test:` in the commit, a note in the gate's report) is
  not borne out by the ruling or source it names.
- The change makes tests pass by a route other than correct behaviour (special-cased inputs,
  constants that match a golden file, rounding chosen to hit an expected value).
- A figure in an output that does not carry its lineage (source document/ledger line and rule id).
- The change alters a figure, or whether there is one, or puts a red flag on a figure that did not carry
  it, for the same documents, facts and rules and does not raise that computation's number in
  `REVISIONS` (`app/computations.py`), or raises one without such a change. A test catches only a new
  flag code (ISS-0081, ISS-0086).
- Changed rounding, date or currency handling without a test citing the source for it. File a
  request for Team 1 in your verdict rather than approving.
