# Contributing

Thanks for looking. This project is small on purpose, and the bar for changes is mostly about
honesty rather than volume.

## Setup

```bash
git clone https://github.com/jimmyjames177414/validwhile
cd validwhile
uv venv && uv pip install -e ".[dev]"
```

You need Python 3.10+ and `git` on your `PATH`. That is the whole list.

**You do not need an API key.** validwhile calls no model, and no test in this repository
talks to an external service. If a change would introduce either, that is a design discussion
before it is a pull request.

## Checks

```bash
uv run pytest -m "not live"        # the suite
uv run ruff check .                # lint
uv run ruff format --check .       # formatting
uv run mypy --strict src/          # types

python examples/stale_claude_md/demo.py             # the demo really works
VALIDWHILE=./.venv/bin/validwhile ./scripts/verify-exit-codes.sh   # 0/1/2 contract
```

CI runs all of that on Python 3.10–3.13 on Linux, plus one macOS and one Windows job.

## The one rule that is not negotiable

**A predicate that cannot be evaluated returns `UNKNOWN`.** Never `PASS`. Never `FAIL`.

If git is missing, the network is down, the file is unreadable, the lockfile is half-written,
or policy says no, the answer is "I could not look", and the record becomes `suspect`.

A change that lets an unevaluable check report `valid` makes this tool actively dangerous, and
will not be merged however elegant it is. `tests/test_predicate_unknown.py` guards it; break
the rule on purpose and watch more than 30 tests fail.

The mirror of that rule matters too: `UNKNOWN` must not manufacture `stale` either. False
alarms are how a check acquires a `|| true`.

## Adding a predicate

The most useful contribution, and deliberately mechanical:

1. Subclass `Predicate` in `src/validwhile/predicates/`.
2. Set `type`, `summary`, `required`; set `network = True` if it makes requests.
3. Implement `evaluate`. Enumerate every case you cannot answer and return `unknown(...)` for
   each. Write that list down in the docstring.
4. Implement `anchor` if the contract can be re-pinned to the current world.
5. `register(YourPredicate())` and import the module in `predicates/__init__.py`.
6. Tests, including at least one UNKNOWN case, and a real fixture rather than a mock.
7. A row in `docs/predicates.md`.

`tests/test_predicate_unknown.py` has a parametrised test that picks up every registered
predicate automatically and asserts none of them can pass on an empty contract, so you get
that one for free.

## Tests: what "real" means here

The entire value of this project is that the check is real, so the tests are too.

* **Git is never mocked.** `tests/test_predicates_git.py` builds throwaway repositories in a
  tmpdir with the real `git` CLI and makes real commits. A mocked `git diff` would prove our
  string handling is self-consistent and prove nothing about whether the tool notices your
  auth module changed.
* **HTTP is a real local server**, not a stubbed client: a loopback `http.server` on an
  ephemeral port. Still offline; still no external dependency.
* **Security tests assert on a canary file.** The command under test writes a file, and the
  test asserts the file is absent. That proves nothing ran, rather than inspecting a message
  that claims nothing ran.

If you add a test that mocks the thing under test, expect to be asked why.

## Good first issues

* **Add a lockfile format** to `dependency_version`: Cargo, Gemfile.lock, go.sum, pnpm,
  Pipfile.lock. Small, self-contained, real fixture plus a malformed case.
* **Improve `scan-rules`** for one markdown pattern it currently misses. `docs/scan-rules.md`
  lists the known gaps honestly; pick one.
* **A new predicate** for a file type or ecosystem you actually use.

## Help wanted (bigger)

These are in the README's "Not built yet" list because they are real gaps, not oversights:

* Mem0 / Zep / Letta adapters, so memories already in those stores can carry contracts.
* An MCP server, so an agent can ask "is this still valid?" before injecting a memory.
* Cascade invalidation: a dependency graph, so retiring B flags the A that rested on it.
* Function-level evidence binding, so a claim about one function does not bind to a whole
  file.

## Style

* `ruff` decides formatting; do not argue with it, and do not hand-format around it.
* Full type annotations. `mypy --strict` is clean and stays clean.
* Comments explain **why**, especially where the code is deliberately doing the less obvious
  thing. There are several of those, and each one has a note saying so.
* No new runtime dependencies without a good reason. Today there is exactly one, `tomli`, and
  only on Python 3.10.

## Evidence honesty

Borrowed from the project this belongs to, and applied here:

* No invented numbers. Any number in the README must be reproducible by a command in the
  README, or explicitly labelled illustrative.
* Prior art is cited by name and prominently. Every mechanism here has ancestors; naming them
  is what makes the project credible.
* Banned: "first ever", "revolutionary", "solves hallucination", "state of the art".

If a feature cannot be finished to tested-and-honest quality, it does not ship as a stub. It
goes in "Not built yet" and becomes an issue. A stub that looks implemented is worse than an
admitted gap.

## Reporting security issues

See [SECURITY.md](SECURITY.md). Private advisory, not a public issue.
