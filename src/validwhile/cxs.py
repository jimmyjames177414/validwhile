"""CXS v0.1 interop: emit stale memories as Interventions.

validwhile makes no model calls, so most of the Context Experiment Interchange Spec -- Trial,
Outcome, ModelDescriptor, RunManifest -- simply does not apply to it. Claiming conformance to
objects we never produce would be exactly the kind of unearned badge the shared foundation
forbids.

What *does* apply is the ``Intervention`` object. A stale memory is a proposal to remove
something from an agent's context, which is a ``kind: "remove"`` intervention with a
deterministic selector. A sibling tool can take that file and measure whether removing those
memories changes task success -- the experiment validwhile cannot run on its own, and the one
that would actually justify the project.

Interop is by file only. Nothing here imports another project, and nothing here needs to.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .models import Memory
from .states import NEEDS_ATTENTION, State

CXS_VERSION = "0.1"


def intervention_for(memory: Memory) -> dict[str, Any]:
    """One CXS Intervention describing "drop this memory from the context"."""
    return {
        "id": f"validwhile:{memory.id}",
        "kind": "remove",
        "selector": {"type": "memory_id", "value": memory.id},
        "description": (
            f"Withhold a {memory.state.value} claim from context: {memory.claim}"
            + (f" ({memory.last_reason})" if memory.last_reason else "")
        ),
        "deterministic": True,
        "implementation": f"validwhile.predicates.{memory.valid_while.type}:v1",
    }


def interventions(
    memories: Iterable[Memory],
    *,
    states: frozenset[State] = NEEDS_ATTENTION,
) -> list[dict[str, Any]]:
    """Interventions for every memory in one of ``states``, plus the mandatory control arm.

    The ``noop`` control is not optional decoration. CXS makes it mandatory for any experiment
    that reports an effect, because "success went up when we removed the stale memories" means
    nothing without "and here is what happened when we removed nothing".
    """
    selected = [memory for memory in memories if memory.state in states]
    out: list[dict[str, Any]] = [
        {
            "id": "validwhile:control",
            "kind": "noop",
            "selector": {"type": "none", "value": ""},
            "description": "Control arm: inject every memory unchanged, including stale ones.",
            "deterministic": True,
            "implementation": "validwhile.cxs.control:v1",
        }
    ]
    out.extend(intervention_for(memory) for memory in selected)
    return out


def export_document(memories: Iterable[Memory]) -> dict[str, Any]:
    """A single JSON document: the interventions plus enough provenance to trace them back."""
    from . import __version__

    items = interventions(memories)
    return {
        "cxs_version": CXS_VERSION,
        "tool": {"name": "validwhile", "version": __version__},
        "interventions": items,
    }
