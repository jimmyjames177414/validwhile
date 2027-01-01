"""Command line interface.

Exit codes, because this tool exists to be wired into CI:

* ``0`` -- nothing stale. (Suspect records do not fail the build unless you pass ``--strict``;
  a flaky network should not turn your pipeline red, but you should be able to choose that.)
* ``1`` -- at least one claim is stale.
* ``2`` -- the command itself was wrong: no store, unknown predicate, bad arguments.

Built on :mod:`argparse` rather than a CLI framework. One less dependency on the install path
of a tool whose pitch is "costs nothing to run".
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from io import TextIOWrapper
from pathlib import Path
from typing import Any, TextIO

from . import __version__, cxs, predicates, report
from .engine import CheckRun, anchor, check, revalidate
from .errors import PredicateConfigError, UsageError, ValidwhileError
from .gitutil import run_git
from .models import Memory, Source, ValidityContract, apply_transition, new_id, utcnow
from .predicates import EvalContext
from .rules import memory_for, scan_file
from .states import NEEDS_ATTENTION, State
from .store import DB_FILENAME, Store, export_jsonl, find_root, read_jsonl, store_dir

EXIT_OK = 0
EXIT_STALE = 1
EXIT_USAGE = 2

#: Which contract parameter ``--evidence`` fills in, per predicate.
_EVIDENCE_PARAM: dict[str, tuple[str, bool]] = {
    "git_paths_unchanged": ("paths", True),
    "file_exists": ("paths", True),
    "file_absent": ("paths", True),
    "file_checksum": ("path", False),
}

_SOURCE_KINDS: tuple[str, ...] = ("human", "agent", "scan")


# ---------------------------------------------------------------------------------------
# argument plumbing
# ---------------------------------------------------------------------------------------


def _context_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="project root (default: nearest directory with .validwhile, else cwd)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=10.0,
        metavar="SECONDS",
        help="per-predicate wall-clock budget (default: 10)",
    )
    parser.add_argument(
        "--workers", type=int, default=None, metavar="N", help="parallel predicate evaluations"
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="never touch the network; URL predicates report suspect instead",
    )
    parser.add_argument(
        "--allow-commands",
        action="store_true",
        help="permit command_exit_code predicates you authored to run (OFF by default)",
    )
    parser.add_argument(
        "--allow-imported-commands",
        action="store_true",
        help="also permit command predicates that arrived via `import` (see SECURITY.md)",
    )
    parser.add_argument(
        "--include-uncommitted",
        action="store_true",
        help="compare git evidence against the working tree, not just committed history",
    )


def _root_for(args: argparse.Namespace) -> Path:
    if args.root is not None:
        return Path(args.root).resolve()
    found = find_root(Path.cwd())
    return found if found is not None else Path.cwd().resolve()


def _context(args: argparse.Namespace, root: Path, lookup: Any = None) -> EvalContext:
    return EvalContext(
        repo_root=root,
        now=utcnow(),
        allow_commands=bool(args.allow_commands),
        allow_imported_commands=bool(args.allow_imported_commands),
        offline=bool(args.offline),
        timeout=float(args.timeout),
        include_uncommitted=bool(args.include_uncommitted),
        lookup=lookup,
    )


def _parse_params(pairs: list[str] | None, json_pairs: list[str] | None) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for raw in pairs or []:
        key, sep, value = raw.partition("=")
        if not sep or not key:
            raise UsageError(f"--param expects KEY=VALUE, got {raw!r}")
        params[key] = value
    for raw in json_pairs or []:
        key, sep, value = raw.partition("=")
        if not sep or not key:
            raise UsageError(f"--param-json expects KEY=JSON, got {raw!r}")
        try:
            params[key] = json.loads(value)
        except json.JSONDecodeError as exc:
            raise UsageError(f"--param-json value for {key!r} is not valid JSON: {exc}") from exc
    return params


def _states(values: list[str] | None) -> list[State] | None:
    if not values:
        return None
    out: list[State] = []
    for value in values:
        try:
            out.append(State(value))
        except ValueError as exc:
            legal = ", ".join(state.value for state in State)
            raise UsageError(f"unknown state {value!r}; expected one of: {legal}") from exc
    return out


def _emit(stream: TextIO, payload: Any) -> None:
    json.dump(payload, stream, indent=2, sort_keys=True)
    stream.write("\n")


# ---------------------------------------------------------------------------------------
# commands
# ---------------------------------------------------------------------------------------


def cmd_init(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = Path(args.root).resolve() if args.root else Path.cwd().resolve()
    existed = (store_dir(root) / "store.db").is_file()
    with Store.create(root):
        pass
    if existed:
        print(f"store already present at {store_dir(root)}", file=out)
    else:
        print(f"initialised validwhile store at {store_dir(root)}", file=out)
        print("next: validwhile add \"<claim>\" --evidence '<path glob>'", file=out)
    return EXIT_OK


def cmd_add(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    params = _parse_params(args.param, args.param_json)
    evidence = list(args.evidence or [])

    predicate_type = args.while_type
    if predicate_type is None:
        if not evidence:
            raise UsageError("--while is required (or pass --evidence for git_paths_unchanged)")
        predicate_type = "git_paths_unchanged"
    predicate = predicates.get(predicate_type)

    mapping = _EVIDENCE_PARAM.get(predicate_type)
    if mapping is not None and evidence:
        name, is_list = mapping
        params.setdefault(name, evidence if is_list else evidence[0])

    memory = Memory(
        id=new_id(),
        claim=args.claim,
        valid_while=ValidityContract(type=predicate_type, params=params),
        evidence=evidence,
        source=Source(kind=args.source_kind, ref=args.source),
        confidence=args.confidence,
    )

    with Store.open(root) as store:
        ctx = _context(args, root, lookup=lambda _id: None)
        anchored = anchor(memory, ctx)
        try:
            predicate.validate(memory.valid_while)
        except PredicateConfigError as exc:
            if anchored:
                raise
            print(f"warning: {exc}", file=err)
            print(
                "warning: contract could not be anchored against the current state of the "
                "world; stored as `proposed`",
                file=err,
            )
        else:
            outcome = check([memory], ctx, workers=1).outcomes[0]
            if not anchored:
                print("warning: contract could not be anchored; stored unverified", file=err)
            memory = outcome.memory
        store.put(memory)

    if args.json:
        _emit(out, memory.to_json())
    else:
        print(f"{memory.id}  {memory.state.value}  {memory.claim}", file=out)
        if memory.last_reason:
            print(f"    why      {memory.last_reason}", file=out)
    return EXIT_OK


def cmd_check(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    with Store.open(root) as store:
        memories = store.all()
        if args.dry_run:
            _dry_run(memories, args, out)
            return EXIT_OK
        index = {memory.id: memory for memory in memories}
        run = check(memories, _context(args, root, lookup=index.get), workers=args.workers)
        if not args.no_write:
            store.put_many(run.changed())

    code = _exit_code(run, strict=args.strict)
    if args.json:
        _emit(out, report.render_json(run, exit_code=code))
    else:
        stage = _store_to_stage(args, root)
        out.write(report.render_text(run, verbose=args.verbose, stage=stage))
    return code


def _store_to_stage(args: argparse.Namespace, root: Path) -> str | None:
    """The store as `git add` takes it from here, if it is committed and a commit may be next."""
    database = store_dir(root) / DB_FILENAME
    if not args.include_uncommitted:
        return None
    if not run_git(root, ["ls-files", "--error-unmatch", "--", str(database)], args.timeout).ok:
        return None
    try:
        return store_dir(root).relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return store_dir(root).as_posix()


def _exit_code(run: CheckRun, *, strict: bool) -> int:
    if run.stale_count:
        return EXIT_STALE
    if strict and run.suspect_count:
        return EXIT_STALE
    return EXIT_OK


def _dry_run(memories: list[Memory], args: argparse.Namespace, out: TextIO) -> None:
    """Say what a check WOULD touch. No model calls exist to count -- there are never any."""
    network: list[Memory] = []
    commands: list[Memory] = []
    for memory in memories:
        try:
            predicate = predicates.get(memory.valid_while.type)
        except ValidwhileError:
            continue
        if predicate.network:
            network.append(memory)
        if memory.valid_while.type == "command_exit_code":
            commands.append(memory)

    noun = "memory" if len(memories) == 1 else "memories"
    print(f"{len(memories)} {noun} in this store.", file=out)
    print("model calls: 0 (validwhile never calls a model)", file=out)
    print(f"network requests: {0 if args.offline else len(network)}", file=out)
    for memory in network:
        print(f"  {memory.id[:8]}  {memory.valid_while.get('url')}", file=out)
    would_run = bool(args.allow_commands)
    print(
        f"subprocess commands: {len(commands) if would_run else 0} "
        f"({len(commands)} present, "
        f"{'enabled' if would_run else 'DISABLED - pass --allow-commands'})",
        file=out,
    )
    for memory in commands:
        print(
            f"  {memory.id[:8]}  [{memory.origin}]  {memory.valid_while.get('command')}", file=out
        )


def cmd_list(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    with Store.open(root) as store:
        memories = store.all(_states(args.state))
    if args.json:
        _emit(out, [memory.to_json() for memory in memories])
    else:
        out.write(report.render_list(memories))
    return EXIT_OK


def cmd_show(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    with Store.open(root) as store:
        memory = store.resolve(args.id)
    if args.json:
        _emit(out, memory.to_json())
        return EXIT_OK
    print(f"id         {memory.id}", file=out)
    print(f"claim      {memory.claim}", file=out)
    print(f"state      {memory.state.value}", file=out)
    print(f"origin     {memory.origin}", file=out)
    ref = f" ({memory.source.ref})" if memory.source.ref else ""
    print(f"source     {memory.source.kind}{ref}", file=out)
    print(
        f"confidence {memory.confidence}  (author-asserted; validwhile never computes it)",
        file=out,
    )
    print(f"observed   {memory.observed_at}", file=out)
    print(f"verified   {memory.verified_at}", file=out)
    print(f"evidence   {', '.join(memory.evidence) or '(none)'}", file=out)
    print(f"valid_while {json.dumps(memory.valid_while.to_json(), sort_keys=True)}", file=out)
    if memory.last_reason:
        print(f"last check {memory.last_checked_at}: {memory.last_reason}", file=out)
    if memory.history:
        print("history", file=out)
        for entry in memory.history:
            print(
                f"  {entry.at}  {entry.from_state.value} -> {entry.to_state.value}  {entry.reason}",
                file=out,
            )
    return EXIT_OK


def cmd_revalidate(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    with Store.open(root) as store:
        everything = store.all()
        lookup = {memory.id: memory for memory in everything}.get
        if args.all_stale:
            targets = [memory for memory in everything if memory.state is State.STALE]
        else:
            if not args.id:
                raise UsageError("give one or more ids, or --all-stale")
            targets = [store.resolve(value) for value in args.id]
        ctx = _context(args, root, lookup=lookup)
        outcomes = [revalidate(memory, ctx) for memory in targets]
        store.put_many([outcome.memory for outcome in outcomes])

    if args.json:
        _emit(out, [outcome.to_json() for outcome in outcomes])
    else:
        if not outcomes:
            print("nothing to revalidate", file=out)
        for outcome in outcomes:
            print(
                f"{outcome.memory.id}  {outcome.previous_state.value} -> "
                f"{outcome.memory.state.value}  {outcome.result.reason}",
                file=out,
            )
            if outcome.state in NEEDS_ATTENTION and outcome.result.detail.get("matches_nothing"):
                short = report.short_id(outcome.memory.id, [memory.id for memory in everything])
                print("\n".join(report.render_action(outcome, short)), file=out)
    return EXIT_OK


def cmd_invalidate(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    with Store.open(root) as store:
        memory = store.resolve(args.id)
        apply_transition(memory, State.INVALIDATED, args.reason)
        store.put(memory)
    print(f"{memory.id}  invalidated  {args.reason}", file=out)
    return EXIT_OK


def cmd_supersede(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    with Store.open(root) as store:
        old = store.resolve(args.id)
        replacement = store.resolve(args.by)
        old.valid_while = ValidityContract(
            type="superseded_by", params={"memory_id": replacement.id}
        )
        apply_transition(old, State.SUPERSEDED, f"superseded by {replacement.id}")
        store.put(old)
    print(f"{old.id}  superseded by  {replacement.id}", file=out)
    return EXIT_OK


def cmd_scan_rules(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    path = Path(args.file)
    if not path.is_file():
        raise UsageError(f"{path} does not exist")
    try:
        proposals = scan_file(path)
    except OSError as exc:
        raise UsageError(f"could not read {path}: {exc}") from exc

    try:
        display = str(path.resolve().relative_to(root))
    except ValueError:
        display = str(path)

    if not args.apply:
        if args.json:
            _emit(out, [proposal.to_json() for proposal in proposals])
        else:
            print(f"{len(proposals)} candidate claim(s) in {display}", file=out)
            print("scan-rules PROPOSES; read each one before --apply.\n", file=out)
            for proposal in proposals:
                print(f'  {display}:{proposal.line}  "{proposal.claim}"', file=out)
                joined = ", ".join(proposal.evidence + proposal.urls) or "(none found)"
                print(f"      evidence  {joined}", file=out)
        return EXIT_OK

    created: list[Memory] = []
    with Store.open(root) as store:
        ctx = _context(args, root, lookup=lambda _id: None)
        for proposal in proposals:
            memory = memory_for(proposal, root, display)
            if anchor(memory, ctx):
                memory = check([memory], ctx, workers=1).outcomes[0].memory
            created.append(memory)
        store.put_many(created)

    if args.json:
        _emit(out, [memory.to_json() for memory in created])
    else:
        for memory in created:
            print(f"{memory.id}  {memory.state.value}  {memory.claim}", file=out)
        print(f"\nadded {len(created)} memories from {display}", file=out)
    return EXIT_OK


def cmd_export(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    with Store.open(root) as store:
        memories = store.all(_states(args.state))

    if args.format == "cxs":
        payload = cxs.export_document(
            [memory for memory in memories if memory.state in NEEDS_ATTENTION]
        )
        if args.output:
            with Path(args.output).open("w", encoding="utf-8") as handle:
                _emit(handle, payload)
            print(f"wrote {len(payload['interventions'])} interventions to {args.output}", file=err)
        else:
            _emit(out, payload)
        return EXIT_OK

    if args.output:
        with Path(args.output).open("w", encoding="utf-8") as handle:
            written = export_jsonl(memories, handle)
        print(f"wrote {written} memories to {args.output}", file=err)
    else:
        export_jsonl(memories, out)
    return EXIT_OK


def cmd_import(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    root = _root_for(args)
    path = Path(args.file)
    if not path.is_file():
        raise UsageError(f"{path} does not exist")

    added = 0
    skipped = 0
    replaced = 0
    command_records = 0
    with path.open(encoding="utf-8") as handle, Store.open(root) as store:
        batch: list[Memory] = []
        for memory in read_jsonl(handle):
            if memory.valid_while.type == "command_exit_code":
                command_records += 1
            existing = store.get(memory.id)
            if existing is not None:
                if args.on_conflict == "skip":
                    skipped += 1
                    continue
                replaced += 1
            else:
                added += 1
            batch.append(memory)
        store.put_many(batch)

    print(f"imported {added} new, replaced {replaced}, skipped {skipped}", file=out)
    if command_records:
        # Loud on purpose. This is the one import that can turn into code execution.
        print(
            f"WARNING: {command_records} imported record(s) carry command_exit_code predicates.\n"
            "         They will NOT run unless you pass BOTH --allow-commands and\n"
            "         --allow-imported-commands. Read them first: validwhile list --json",
            file=err,
        )
    return EXIT_OK


def cmd_predicates(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    rows = predicates.describe()
    width = max(len(name) for name, _, _ in rows)
    for name, summary, required in rows:
        needs = f"  (requires: {', '.join(required)})" if required else ""
        print(f"{name:<{width}}  {summary}{needs}", file=out)
    return EXIT_OK


# ---------------------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="validwhile",
        description=(
            "Re-check stored facts against the world. A stored fact carries the condition "
            "that would make it false, as code you can re-run. No model is ever called."
        ),
    )
    parser.add_argument("--version", action="version", version=f"validwhile {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    init = subparsers.add_parser("init", help="create a .validwhile store")
    init.add_argument("--root", type=Path, default=None)
    init.set_defaults(handler=cmd_init)

    add = subparsers.add_parser("add", help="record a claim and the condition that keeps it true")
    add.add_argument("claim")
    add.add_argument(
        "--while",
        dest="while_type",
        choices=predicates.available(),
        default=None,
        help="predicate type (default: git_paths_unchanged when --evidence is given)",
    )
    add.add_argument("--evidence", action="append", metavar="PATH_OR_GLOB")
    add.add_argument("--param", action="append", metavar="KEY=VALUE")
    add.add_argument("--param-json", action="append", metavar="KEY=JSON", dest="param_json")
    add.add_argument("--source", default=None, metavar="REF", help="e.g. CLAUDE.md:42")
    add.add_argument("--source-kind", choices=_SOURCE_KINDS, default="human")
    add.add_argument(
        "--confidence",
        type=float,
        default=None,
        help="author-asserted only; validwhile never computes or adjusts this",
    )
    add.add_argument("--json", action="store_true")
    _context_options(add)
    add.set_defaults(handler=cmd_add)

    check_cmd = subparsers.add_parser(
        "check", help="re-evaluate every claim; exit 1 if anything is stale"
    )
    check_cmd.add_argument("--json", action="store_true")
    check_cmd.add_argument(
        "--strict", action="store_true", help="also exit 1 when a claim is suspect"
    )
    check_cmd.add_argument("--verbose", action="store_true", help="list healthy records too")
    check_cmd.add_argument(
        "--no-write",
        action="store_true",
        help="report without recording the new states (use this in a pre-commit hook)",
    )
    check_cmd.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be touched (network, subprocesses) without evaluating",
    )
    _context_options(check_cmd)
    check_cmd.set_defaults(handler=cmd_check)

    list_cmd = subparsers.add_parser("list", help="list stored memories")
    list_cmd.add_argument("--state", action="append", metavar="STATE")
    list_cmd.add_argument("--json", action="store_true")
    list_cmd.add_argument("--root", type=Path, default=None)
    list_cmd.set_defaults(handler=cmd_list)

    show = subparsers.add_parser("show", help="print one memory in full")
    show.add_argument("id")
    show.add_argument("--json", action="store_true")
    show.add_argument("--root", type=Path, default=None)
    show.set_defaults(handler=cmd_show)

    reval = subparsers.add_parser(
        "revalidate", help="re-anchor a claim against the world as it is now"
    )
    reval.add_argument("id", nargs="*")
    reval.add_argument("--all-stale", action="store_true")
    reval.add_argument("--json", action="store_true")
    _context_options(reval)
    reval.set_defaults(handler=cmd_revalidate)

    invalidate = subparsers.add_parser("invalidate", help="retire a claim permanently")
    invalidate.add_argument("id")
    invalidate.add_argument("--reason", required=True)
    invalidate.add_argument("--root", type=Path, default=None)
    invalidate.set_defaults(handler=cmd_invalidate)

    supersede = subparsers.add_parser("supersede", help="mark a claim as replaced by another")
    supersede.add_argument("id")
    supersede.add_argument("--by", required=True, metavar="ID")
    supersede.add_argument("--root", type=Path, default=None)
    supersede.set_defaults(handler=cmd_supersede)

    scan = subparsers.add_parser(
        "scan-rules", help="propose claims and evidence bindings from CLAUDE.md / AGENTS.md"
    )
    scan.add_argument("file")
    scan.add_argument("--json", action="store_true")
    scan.add_argument("--apply", action="store_true", help="store the proposals (read them first)")
    _context_options(scan)
    scan.set_defaults(handler=cmd_scan_rules)

    export = subparsers.add_parser("export", help="write the store as JSONL, or as CXS v0.1")
    export.add_argument("--output", "-o", default=None)
    export.add_argument("--format", choices=("jsonl", "cxs"), default="jsonl")
    export.add_argument("--state", action="append", metavar="STATE")
    export.add_argument("--root", type=Path, default=None)
    export.set_defaults(handler=cmd_export)

    import_cmd = subparsers.add_parser("import", help="load a JSONL export (marked untrusted)")
    import_cmd.add_argument("file")
    import_cmd.add_argument("--on-conflict", choices=("skip", "replace"), default="skip")
    import_cmd.add_argument("--root", type=Path, default=None)
    import_cmd.set_defaults(handler=cmd_import)

    predicates_cmd = subparsers.add_parser("predicates", help="list available predicate types")
    predicates_cmd.set_defaults(handler=cmd_predicates)

    return parser


def main(
    argv: Sequence[str] | None = None,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Entry point. Returns an exit code rather than calling ``sys.exit``, so tests can drive it."""
    for stream in (sys.stdout, sys.stderr):
        # A file name the terminal cannot show must not end the report in a traceback.
        if isinstance(stream, TextIOWrapper):
            stream.reconfigure(errors="backslashreplace")
    stdout = out if out is not None else sys.stdout
    stderr = err if err is not None else sys.stderr
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        handler = args.handler
        result: int = handler(args, stdout, stderr)
        return result
    except ValidwhileError as exc:
        print(f"validwhile: {exc}", file=stderr)
        return EXIT_USAGE
    except BrokenPipeError:  # pragma: no cover -- `validwhile list | head`
        return EXIT_OK


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
