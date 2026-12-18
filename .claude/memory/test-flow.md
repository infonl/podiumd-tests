# The test flow is podiumd-tests'

podiumd-tests owns the test flow (user, 2026-12-15): `docs/test-flow.md` is the source of truth for the order of
check-env, smoke, doctor, bootstrap, the tier and unbootstrap, for when a result still counts, and for the commands
and exit codes a pipeline calls.

**Why:** the user wants the knowledge of the flow guarded in this project, not spread over pipelines.

**How to apply:**

- Change the flow first in `docs/test-flow.md` and the code (`valid_results.VALID_FOR`, the CLI), with unit tests;
  then hand the pipeline change to ExternalsPodiumD with the commit. Never ask a pipeline to keep a rule of its own.
- Bootstrap and unbootstrap stay separate steps; every bootstrap is followed by an unbootstrap. Never add a profile
  setting or code path that keeps a bootstrap between runs.
- A change to a validity period or to what invalidates a result is the user's decision.

Related: [[feedback-commits]], [[comments-and-help-texts]].
