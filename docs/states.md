# States

Seven states, one safety rule. The rule is the part worth reading.

```
                    ┌──────────────┐
                    │   proposed   │  claim recorded, evidence not confirmed
                    └──────┬───────┘
                           │ first check passes, contract anchored
                           ▼
   ┌────────────────►┌──────────────┐◄──────────── revalidate ──────────┐
   │                 │   verified   │  anchor pinned to the world now   │
   │                 └──────┬───────┘                                   │
   │                        │ a later check passes                      │
   │                        ▼                                           │
   │   PASS          ┌──────────────┐                                   │
   └─────────────────│    valid     │  safe to put in a prompt          │
                     └──┬────────┬──┘                                   │
              UNKNOWN   │        │  FAIL                                │
                        ▼        ▼                                      │
              ┌──────────────┐  ┌──────────────┐                        │
              │   suspect    │  │    stale     │────────────────────────┘
              │ could not    │  │ the evidence │
              │ be evaluated │  │ changed      │
              └──────────────┘  └──────────────┘

  invalidated  : retired by a human. terminal, never re-checked.
  superseded   : replaced by another memory. terminal.
```

## The safety rule

A predicate that cannot be evaluated returns `UNKNOWN`, and **`UNKNOWN` never improves a
record's standing**:

* it never produces `valid`: treating an unreachable check as "still true" is the failure
  mode that would make this tool actively harmful;
* it never manufactures `stale` either, because "I could not look" is not evidence that the world
  changed, and false alarms are how a check acquires a `|| true`;
* on a record that is already `stale`, it leaves it `stale`. Downgrading a confirmed problem
  to a suspicion because the network blipped would be a silent regression, so
  `stale → suspect` is not a legal transition at all.

`tests/test_predicate_unknown.py` enforces this. Sabotaging the rule so `UNKNOWN` returns
`valid` fails more than 30 tests.

## Verdict to state

| Current | PASS | FAIL | UNKNOWN | PASS + `revalidate` |
|---|---|---|---|---|
| `proposed` | `verified` | `stale` | `suspect` | `verified` |
| `verified` | `valid` | `stale` | `suspect` | `verified` |
| `valid` | `valid` | `stale` | `suspect` | `verified` |
| `suspect` | `valid` | `stale` | `suspect` | `verified` |
| `stale` | **`stale`** | `stale` | **`stale`** | `verified` |
| `invalidated` | - | - | - | - |
| `superseded` | - | - | - | - |

## Why `stale` does not clear itself

A passing check on a stale record leaves it stale. `stale` means *a human should re-read this
claim before an agent is told it again*, and a predicate that happens to pass on a later run
(a reverted file, a restored `ETag`) has not re-read anything.

`validwhile revalidate <id>` is the way out. It re-anchors the contract against the world as
it is now and then re-checks, which is a deliberate act by someone who has looked at the
claim. If the re-anchor itself fails, the record is not cleared: it stays stale.

## Why `verified` and `valid` are separate

`verified` means *the contract was just pinned to the current state of the world*: `add`,
`revalidate`, or a first successful check. `valid` means *a later check confirmed it still
holds*.

The distinction is small but load-bearing: `valid` implies time has passed and nothing broke,
which is a stronger statement than "we just wrote down what is true right now". It also makes
`proposed → valid` impossible, so a record can never look confirmed without an anchor.

## Terminal states

`invalidated` and `superseded` are never re-checked. A retired claim cannot drag a build red,
and a superseded one is already answered by its replacement.

Reach them with `validwhile invalidate <id> --reason "..."` and
`validwhile supersede <old> --by <new>`.

## History

Every real transition appends to `history`, which is never rewritten. A transition to the
state a record is already in is a **re-stamp**, not a transition: it updates
`last_checked_at`/`last_reason` and appends nothing. Without that, a nightly `check` on a
healthy store would grow every record forever.
