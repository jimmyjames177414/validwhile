# CXS v0.1 interop

validwhile can emit its stale and suspect memories as **Context Experiment Interchange Spec
v0.1 Interventions**, so another tool can run the experiment validwhile cannot run on its own.

```bash
validwhile export --format cxs -o interventions.json
```

## What is and is not claimed

validwhile makes **no model calls**, so most of CXS — `Trial`, `Outcome`, `ModelDescriptor`,
`RunManifest` — simply does not apply to it. Those objects describe executions of a model, and
there are none here. Claiming conformance to objects we never produce would be an unearned
badge.

What does apply is `Intervention`. A stale memory is a proposal to remove something from an
agent's context, which is a `kind: "remove"` intervention with a deterministic selector.

The schema is vendored at
[`schemas/cxs-0.1/intervention.schema.json`](../schemas/cxs-0.1/intervention.schema.json) and
`tests/test_schema_conformance.py` validates real `export --format cxs` output against it.
Conformance is a claim about files, so it is asserted against files the test run actually
produced.

## The output

```json
{
  "cxs_version": "0.1",
  "tool": { "name": "validwhile", "version": "0.1.0" },
  "interventions": [
    {
      "id": "validwhile:control",
      "kind": "noop",
      "selector": { "type": "none", "value": "" },
      "description": "Control arm: inject every memory unchanged, including stale ones.",
      "deterministic": true,
      "implementation": "validwhile.cxs.control:v1"
    },
    {
      "id": "validwhile:01M1HYH4A5RAZ2E9Z97NHZTB20",
      "kind": "remove",
      "selector": { "type": "memory_id", "value": "01M1HYH4A5RAZ2E9Z97NHZTB20" },
      "description": "Withhold a stale claim from context: Authentication uses JWT bearer tokens (src/auth/** changed after this was verified)",
      "deterministic": true,
      "implementation": "validwhile.predicates.git_paths_unchanged:v1"
    }
  ]
}
```

The `noop` control arm is always emitted and is not optional decoration. CXS makes a control
mandatory for any experiment that reports an effect, because "task success went up when we
removed the stale memories" means nothing without "and here is what happened when we removed
nothing."

## The experiment this is for

**Does gating stale memories out of an agent's context measurably improve task success?**

That is the question that would justify this whole project, and validwhile does not answer it.
It cannot: answering it needs a model, a task set, repeats, a control arm and a confidence
interval, none of which live here. What validwhile can do is produce the intervention list
deterministically and for free, which is the tedious half.

If you run that experiment, the statistical rules in the CXS spec apply — paired by item,
bootstrap CI over items, state N, report the minimum detectable effect so a null result is
distinguishable from an underpowered one. Methodology reference, cited rather than claimed:
Miller, *Adding Error Bars to Evals* ([arXiv:2411.00640](https://arxiv.org/abs/2411.00640)).

## Interop is by file, never by import

Nothing in validwhile imports a sibling project, and nothing needs to. That is deliberate: a
shared runtime package would make the repositories rise and fall together and make each one
un-cloneable in isolation. A duplicated schema file is cheaper than a version knot.
