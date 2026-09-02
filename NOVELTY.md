# NOVELTY.md — validwhile

Novelty gate completed 2026-09-02, before any code was written. This project was **renamed and
substantially reframed** as a result. Every claim below is sourced.

---

## 1. Problem

Agent memory systems decide a stored fact is wrong when *someone tells them* — a contradicting
fact arrives, an episode is narrated, an LLM judges a conflict. None of them notice when **the
world changed and nobody said anything**: the auth module was rewritten, the pricing page was
updated, the dependency was bumped. The memory sits there, confident and wrong, and gets
injected into the next prompt.

## 2. Existing closest projects

### Agent memory — invalidation mechanics
| System | How it invalidates | External re-check? | Git-aware? | Declarative on the record? |
|---|---|---|---|---|
| Mem0 | LLM-judged ADD/UPDATE/DELETE on write | no | no | no |
| Zep / Graphiti ([arXiv:2501.13956](https://arxiv.org/abs/2501.13956)) | bi-temporal `t_valid`/`t_invalid`; LLM contradiction detection when **new information arrives** | no | no | no |
| Letta / MemGPT | agent self-edit | no | no | no |
| cognee | LLM-judged | no | no | no |
| MemStrata ([arXiv:2606.26511](https://arxiv.org/abs/2606.26511)) | deterministic non-LLM supersession rule | no | no | no |
| **MemGuard** ([github](https://github.com/ac12644/MemGuard), 2★) | **externally computed heuristics**: source-URL re-fetch, statistical decay curves, LLM semantic drift | yes (URLs) | **no** | **no** — computed post-hoc |
| **EvidenceSpine** ([github](https://github.com/rivastava/EvidenceSpine), 2★) | **re-reads live files, recomputes sha256 over grounded excerpts, flags `evidence_stale`; ships git post-commit/post-merge hooks** | **yes** | **yes** | partly |

### Classical prior art — all of it mature
- **Doyle, *A Truth Maintenance System*** (1979); **de Kleer, *An Assumption-Based TMS*** (1986);
  **AGM belief revision** (1985). Justification-plus-automatic-retraction is a solved 1980s idea,
  and ships in production today in Drools.
- **Bazel Skyframe** action-cache keys, **Nix**, **Rails cache digests** — dependency-tracked
  invalidation by digest over declared inputs, at scale, for a decade.
- **RFC 9110 §13.1.1** — conditional revalidation (ETag / If-None-Match).
- **W3C PROV-O** — records that a derivation happened; has no runtime currentness check.
- **Gray & Cheriton, *Leases*** (SOSP 1989) — see §7; the metaphor is wrong for us.

### Adjacent 2026 projects
- **`lzy02712-spec/agents-md-drift`** — deterministically verifies that paths and package scripts
  referenced by an AGENTS.md still exist.
- **`aantenore/truthlease`** (Apache-2.0, 322 KB Python) — "stops AI agents from acting on stale
  plans, with dependency-aware leases, fenced commits, stale-safe LangGraph resume."
- **Revok** — external-condition-driven but **push-based**: it must be told.
- Seven arXiv papers on stale agent memory, May–July 2026.

## 3. Exact overlap

Stated bluntly, because the original framing for this project was too strong:

- **"No agent memory system re-checks an external executable condition" is FALSE.**
  EvidenceSpine does exactly that, is git-wired, and ships. Verified from its source, not its
  README.
- **The state machine** is a TMS (1979). **The retraction semantics** are AGM (1985).
- **Digest-over-declared-inputs** is a build-system action-cache key.
- **Conditional revalidation** is RFC 9110.
- **Evidence-linked claims** are PROV-O.
- **The problem statement** is the subject of seven 2026 papers.
- **The original name** was already taken by an adjacent Apache-2.0 project.

## 4. Exact differentiation

The honest pitch is **three qualifiers deep**: *pull-based, multi-predicate, and it gates
context injection.*

1. **Pull-based re-evaluation as the primary model.** Mem0 needs a contradicting fact; Graphiti
   needs a new episode; Revok must be told. Nothing re-evaluates a belief **on demand, against
   the world, unprompted** — except EvidenceSpine, for a single predicate type.
2. **A pluggable predicate taxonomy under one interface.** Git paths, git reachability, ETag /
   Last-Modified, file checksum, dependency version, explicit expiry, supersession, and an
   arbitrary-command escape hatch — all behind one `valid_while` field with a uniform state
   machine. EvidenceSpine ships checksums; agents-md-drift ships path existence; HTTP ships
   ETag; Bazel ships input hashing. **Nobody has assembled them.**
3. **Gating the prompt-assembly step specifically.** Others gate *actions* (MemLineage),
   *durable effects* (CommitGuard), or *plan execution* (aantenore/truthlease). Deciding **what
   a model is allowed to be told it knows** is the less-occupied position.
4. **The predicate as a declared, portable, serialisable artifact.** In a TMS the justification
   is an internal graph; in Bazel it is implicit in the action graph. A `valid_while` field that
   travels *with the fact*, is human-readable, and can be re-executed later by a different
   process is a genuine packaging contribution.

**This is a synthesis-and-packaging contribution, not a conceptual one.** The README says so.

On the CLAUDE.md wedge specifically: `agents-md-drift` checks that *referenced paths and scripts
still exist*. validwhile binds a **content claim** to **git history** — "has the evidence for
this sentence changed since it was written." Related, harder, and not the same thing.

## 5. Why someone would use this instead

- Your `CLAUDE.md` says the auth uses JWT and `src/auth/**` changed 40 commits ago.
- You want a deterministic, auditable, **LLM-free** staleness check that costs nothing to run.
- You want it in CI and in a pre-commit hook, exiting non-zero.
- You are not looking to replace your memory store — validwhile sits beside it.
- **You have no API key.** validwhile is the only project in this family whose demo needs no
  model access at all.

## 6. Research questions this makes askable

1. What fraction of a mature repo's agent instruction file is stale at any given moment?
2. How fast does an agent rules file decay — half-life in commits?
3. Which predicate types catch the most real staleness per unit of cost?
4. Does gating stale memories out of context measurably improve agent task success? (This is
   the question that would justify the whole project, and we do not yet have the answer.)
5. How often does "evidence changed" actually mean "claim is now false"?

## 7. Claims we MUST NOT make

| Forbidden claim | Why it is false | Source |
|---|---|---|
| "No agent memory system re-checks an external executable condition" | EvidenceSpine does, and is git-wired | github.com/rivastava/EvidenceSpine |
| "Memory validity as an executable predicate is a new abstraction" | JTMS justification (Doyle 1979); Bazel action-cache key | Doyle 1979; bazel.build/reference/skyframe |
| "Automatic retraction when a justification fails is novel" | Exactly what a JTMS does; ships in Drools | Drools docs |
| "Existing memory systems only expire facts on a TTL" | Mem0 uses LLM-judged ops; Graphiti uses contradiction detection + temporal arithmetic | mem0, graphiti_core sources |
| "Nobody is working on stale agent memory" | Seven arXiv papers, May–Jul 2026 | arXiv:2605.06527, 2606.26511, et al. |
| "No tool checks whether an agent instruction file matches the repo" | agents-md-drift | github.com/lzy02712-spec/agents-md-drift |
| "Leases are the right precedent" | A lease is *defined* by time-bounded expiry, which we reject. Use RFC 9110 conditional revalidation | dl.acm.org/doi/10.1145/74850.74870 |
| "Provenance standards already solve this" *(the inverse error — don't over-concede)* | PROV-O records that a derivation happened, not that its result still holds | w3.org/TR/prov-o |

Also banned: "first ever", "revolutionary", "solves hallucination", "replaces your vector DB".

## 8. Recommendation

**RESHAPE, then GO** — and both happened before implementation:

- **Renamed** `TruthLease` → `validwhile`. The old name collides with a serious Apache-2.0
  project of overlapping thesis, and the "lease" metaphor contradicts our own design (leases
  expire on time; we explicitly refuse to).
- **Reframed** from "nobody does external re-checking" (false) to "pull-based, multi-predicate,
  gates context injection" (defensible, three qualifiers deep).
- **Repositioned** the contribution as synthesis and packaging, stated in the README rather
  than hidden.

The novelty is thinner than the original brief assumed, and two 2026 projects are already
assembling adjacent versions. It survives because the assembled taxonomy, the deterministic
LLM-free execution, and the zero-API-key demo are real, useful, and unoccupied together.
