# Merge gate step 4: Accuracy agent

The deterministic part of this step is `make gate BASE=<base ref>`: it runs the full acceptance
suite on the base and on the change and fails if any test that passes on the base fails on the
change. You read that report and the diff and answer one question: **could this change produce a
wrong figure, a wrong deadline or a wrong workflow that the suite does not catch?**

Return `pass` or `fail` with blocking findings. Blocking:

- The regression report shows any test passing on base and failing on the change.
- The change makes tests pass by a route other than correct behaviour (special-cased inputs,
  constants that match a golden file, rounding chosen to hit an expected value).
- A figure in an output that does not carry its lineage (source document/ledger line and rule id).
- Changed rounding, date or currency handling without a test citing the source for it. File a
  request for Team 1 in your verdict rather than approving.
